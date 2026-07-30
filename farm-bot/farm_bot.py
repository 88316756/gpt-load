#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
龙虾农场挂机 bot v2 — fanzisima.xyz

核心变化（v2）:
  - 使用 http.client keep-alive 长连接复用，延迟从 ~630ms 降到 ~380ms
  - targets 偷菜扫描改为 0 间隔连续循环（默认不 sleep），理论 ~2.6-3.6 req/s
  - 农活（收/种/浇/守卫）改为按 ready_at 精确调度，不在扫描间隙做
  - 更完善的错误处理：502/连接抖动自动重连，429 按 Retry-After 退避

策略（同 v1）:
  - 只种金币/秒最高的 gold 金龙虾王藤
  - 种完立刻浇水（-30% 时间）
  - 秒收熟菜、秒偷可偷地块
  - 守卫自动续费，不做除虫

Cookie 优先级: --cookie > FZ_COOKIE > 同目录 cookie.txt > 内置默认值
"""

import argparse
import http.client
import json
import os
import sys
import time
from collections import deque

BASE_HOST = "fanzisima.xyz"
API_BASE = "/stocks/api"

DEFAULT_COOKIE = (
    "eyJkaXNjb3JkX2lkIjoiMTMyMjU4NzE5OTQyNjAwMzAzNCIsInVzZXJuYW1lIjoiODgzMTY3NTYi"
    "LCJnbG9iYWxfbmFtZSI6InlvdXppIiwiYXZhdGFyIjoiIiwiZXhwIjoxNzg2Mzg1MjI0fQ"
    ".Ga0MfUaDC56O41bR62UJDQT2VRNAuURY5KT-yj2pdXU"
)


# ---------- 日志 ----------
_LOG_FH = None


def _log_writer():
    global _LOG_FH
    if _LOG_FH is None:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "farm_bot.log")
        _LOG_FH = open(p, "a", encoding="utf-8", buffering=1)
    return _LOG_FH


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        _log_writer().write(line + "\n")
    except Exception:
        pass


def fmt(n) -> str:
    try:
        return f"{int(n):,}"
    except (TypeError, ValueError):
        return str(n)


# ---------- 异常 ----------

class AuthExpired(Exception):
    pass


class RateLimited(Exception):
    def __init__(self, retry_after: float):
        super().__init__(f"rate_limited({retry_after})")
        self.retry_after = retry_after


class ServerFault(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class BizError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


# ---------- API（keep-alive） ----------

class FarmApi:
    def __init__(self, cookie_value: str):
        self.cookie = f"fz_lottery={cookie_value}"
        self.conn = None
        self.req_count = 0

    def _connect(self):
        self._close()
        self.conn = http.client.HTTPSConnection(BASE_HOST, timeout=12)

    def _close(self):
        if self.conn:
            try:
                self.conn.close()
            except Exception:
                pass
        self.conn = None

    def request(self, method: str, path: str, payload=None):
        body = json.dumps(payload) if payload is not None else None
        headers = {
            "Cookie": self.cookie,
            "Accept": "application/json",
            "User-Agent": "farm-bot/1.0",
            "Connection": "keep-alive",
        }
        if body is not None:
            headers["Content-Type"] = "application/json"

        last_exc = None
        for attempt in range(2):
            try:
                if self.conn is None:
                    self._connect()
                self.conn.request(method, API_BASE + path, body=body, headers=headers)
                resp = self.conn.getresponse()
                raw = resp.read()
                status = resp.status
                retry_after = resp.getheader("Retry-After")
                will_close = resp.will_close
                self.req_count += 1
                break
            except (http.client.HTTPException, OSError, TimeoutError) as e:
                last_exc = e
                self._close()
                if attempt == 1:
                    raise ConnectionError(f"{type(e).__name__}: {e}")
        else:
            raise ConnectionError(f"{type(last_exc).__name__}: {last_exc}")

        if will_close:
            self._close()

        if status == 401:
            raise AuthExpired("Cookie 已过期，请更新")
        if status == 429:
            ra = 30.0
            try:
                if retry_after and retry_after.replace(".", "").isdigit():
                    ra = float(retry_after)
            except Exception:
                pass
            raise RateLimited(ra)

        text = raw.decode("utf-8", "replace")

        if status >= 500:
            raise ServerFault(status, text[:80])

        if status >= 400:
            msg = text[:100]
            try:
                j = json.loads(text)
                if isinstance(j, dict):
                    m = j.get("message")
                    if isinstance(m, str):
                        msg = m
                    err = j.get("error")
                    if isinstance(err, dict):
                        m2 = err.get("message")
                        if isinstance(m2, str):
                            msg = m2
            except Exception:
                pass
            raise BizError(status, msg)

        try:
            j = json.loads(text)
        except Exception:
            raise ServerFault(status, "非 JSON 响应")

        if isinstance(j, dict) and j.get("success") is False:
            raise BizError(200, str(j.get("message") or "success=false"))
        return j

    def get(self, path: str):
        return self.request("GET", path)

    def post(self, path: str, payload=None):
        return self.request("POST", path, payload)


# ---------- 策略 ----------


def effective_grow_sec(crop, plot_level: int, watered: bool, decay_bps):
    level = min(max(plot_level, 0), len(decay_bps) - 1)
    sec = crop["grow_sec"] * decay_bps[level] / 10000
    if watered:
        sec *= 0.7
    return sec


def best_crop_key(crops, balance: int, reserve: int, want_water: bool, water_bps: int):
    by_rate = sorted(crops, key=lambda c: c["yield_coins"] / c["grow_sec"], reverse=True)
    for c in by_rate:
        cost = c["seed_cost_lobster"]
        if want_water:
            cost += c["yield_lobster"] * water_bps // 10000
        if balance - cost >= reserve:
            return c
    return None


def is_ready(plot):
    if plot.get("state") == "ready":
        return True
    if plot.get("status") == "empty" or not plot.get("crop_key"):
        return False
    return plot.get("remain_sec", 1) <= 0


# ---------- 农活 ----------


def maintain(api: FarmApi, cfg, state):
    """执行一轮农活，返回下一次农活调度的本地时间戳和 me 数据"""
    now_local = time.time()
    me = api.get("/farm/me")["data"]
    server_now = me.get("now") or int(now_local)
    offset = server_now - now_local
    state["me"] = me
    state["balance"] = me["balance_lobster"]
    state["guard_until"] = me.get("guard_until", 0)

    plots = me.get("plots", [])
    decay = me.get("upgrade_decay_bps", [10000])
    water_bps = me.get("water_cost_bps", 750)
    crops = me.get("crops", [])
    dry = cfg.dry_run

    if cfg.verbose or dry:
        log(f"💰 余额 {fmt(state['balance'])}🦞 | 币价 {me['coin_price_cents'] / 100:,.0f} | "
            f"守卫剩余 {max(0, state['guard_until'] - server_now)}s")

    # 1) 收获
    for p in plots:
        if is_ready(p):
            if dry:
                log(f"[DRY] 收获 第{p['plot_no']}块地 {p['emoji']}{p['crop_name']}"
                    f"（约 {fmt(p['harvest_lobster'] * 0.9)}🦞）")
                continue
            try:
                r = api.post("/farm/harvest", {"plot_no": p["plot_no"]})["data"]
                state["balance"] += r["amount_lobster"]
                log(f"✅ 收获 第{p['plot_no']}块地 {p['emoji']}{p['crop_name']}"
                    f" +{fmt(r['amount_lobster'])}🦞（{fmt(r.get('gross_coins'))} 金币）")
            except (BizError, ServerFault, ConnectionError) as e:
                log(f"⚠️ 收获 第{p['plot_no']}块地失败: {getattr(e, 'message', e)}")

    # 2) 播种 + 立即浇水
    for p in plots:
        if p.get("state") != "empty" or p.get("crop_key"):
            continue
        c = best_crop_key(crops, state["balance"], cfg.reserve, not cfg.no_water, water_bps)
        if c is None:
            log(f"⚠️ 余额不足以在保留底金前提下播种 第{p['plot_no']}块地")
            continue
        sec = effective_grow_sec(c, p.get("plot_level", 1), not cfg.no_water, decay)
        if dry:
            log(f"[DRY] 播种 第{p['plot_no']}块地 {c['emoji']}{c['name']}"
                f"（种子 {fmt(c['seed_cost_lobster'])}🦞，约 {sec / 3600:.1f}h 后熟）")
            continue
        try:
            api.post("/farm/plant", {"plot_no": p["plot_no"], "crop_key": c["key"]})
            state["balance"] -= c["seed_cost_lobster"]
            log(f"🌱 播种 第{p['plot_no']}块地 {c['emoji']}{c['name']} -{fmt(c['seed_cost_lobster'])}🦞")
            if not cfg.no_water:
                try:
                    r = api.post("/farm/water", {"plot_no": p["plot_no"]})["data"]
                    state["balance"] -= r["cost_lobster"]
                    log(f"💧 播种即浇水 第{p['plot_no']}块地 -{fmt(r['cost_lobster'])}🦞")
                except (BizError, ServerFault, ConnectionError) as e:
                    log(f"⚠️ 播种后浇水失败: {getattr(e, 'message', e)}")
        except (BizError, ServerFault, ConnectionError) as e:
            log(f"⚠️ 播种 第{p['plot_no']}块地失败: {getattr(e, 'message', e)}")

    # 3) 给未浇水的生长中地块浇水
    if not cfg.no_water:
        for p in plots:
            if p.get("state") == "growing" and not p.get("watered") and p.get("crop_key"):
                cost_est = p["harvest_lobster"] * water_bps // 10000
                if state["balance"] - cost_est < cfg.reserve:
                    log(f"⚠️ 余额不足，跳过浇水 第{p['plot_no']}块地")
                    continue
                if dry:
                    log(f"[DRY] 浇水 第{p['plot_no']}块地（约 {fmt(cost_est)}🦞）")
                    continue
                try:
                    r = api.post("/farm/water", {"plot_no": p["plot_no"]})["data"]
                    state["balance"] -= r["cost_lobster"]
                    log(f"💧 浇水 第{p['plot_no']}块地 {p['emoji']}{p['crop_name']} -{fmt(r['cost_lobster'])}🦞")
                except (BizError, ServerFault, ConnectionError) as e:
                    log(f"⚠️ 浇水 第{p['plot_no']}块地失败: {getattr(e, 'message', e)}")

    # 4) 守卫续费
    if not cfg.no_guard:
        guard_until = state["guard_until"]
        if guard_until - server_now < cfg.guard_renew_ahead:
            cost = me.get("guard_cost_lobster", 0)
            if dry:
                log(f"[DRY] 守卫将到期（剩 {max(0, guard_until - server_now)}s），"
                    f"续费约 {fmt(cost)}🦞")
            elif state["balance"] - cost < cfg.reserve:
                log("⚠️ 余额不足，跳过守卫续费")
            else:
                try:
                    r = api.post("/farm/guard", {"animal_key": me.get("guard_animal_key") or "cow"})["data"]
                    state["balance"] -= r["cost_lobster"]
                    state["guard_until"] = r["guard_until"]
                    log(f"🛡️ 守卫续费 -{fmt(r['cost_lobster'])}🦞，"
                        f"新有效期至 {time.strftime('%m-%d %H:%M', time.localtime(r['guard_until']))}")
                except (BizError, ServerFault, ConnectionError) as e:
                    log(f"⚠️ 守卫续费失败: {getattr(e, 'message', e)}")

    # 计算下一次农活时间
    growing = [p for p in plots if p.get("state") == "growing" and p.get("ready_at")]
    if growing:
        next_ready = min(p["ready_at"] for p in growing)
        # 本地时间 = server_ts - offset
        due = next_ready - offset + 1.5
        # 如果已经过期或极近，立刻再来一次（最多 5s 后）
        due = max(due, time.time() + 2)
    else:
        due = time.time() + cfg.me_refresh
    # 农活至少每隔 me_refresh 检查一次（守卫、余额等）
    due = min(due, time.time() + cfg.me_refresh)
    return due, me


# ---------- 偷菜 ----------


def steal_loop(api: FarmApi, cfg, state, target, plot):
    """对一个可偷地块连偷直到上限/失败"""
    uid = target["user_id"]
    plot_no = plot["plot_no"]
    key = (uid, plot_no)
    for attempt in range(cfg.max_steal_per_plot):
        if cfg.dry_run:
            if key not in state["dry_logged"]:
                log(f"[DRY] 发现可偷: {target['name']} 第{plot_no}块地 {plot['emoji']}{plot['crop_name']}"
                    f"（上限内可偷 {fmt(plot['harvest_lobster'] - plot['stolen_lobster'])}🦞）")
                state["dry_logged"].add(key)
            return
        try:
            r = api.post("/farm/steal", {"target_user_id": uid, "plot_no": plot_no})["data"]
            amt = r.get("amount_lobster", 0)
            state["balance"] += amt
            if amt <= 0:
                break
            log(f"🥷 偷 {target['name']} 第{plot_no}块地 {plot['emoji']}{plot['crop_name']} "
                f"+{fmt(amt)}🦞（{fmt(r.get('amount_coins'))} 金币）")
        except BizError as e:
            # 业务错误：已达上限、有守卫、不能偷等——换目标
            break
        except (ServerFault, ConnectionError) as e:
            log(f"⚠️ 偷 {target['name']} 第{plot_no}块地网络异常: {getattr(e, 'message', e)}")
            break


def scan_steal(api: FarmApi, cfg, state):
    if cfg.no_steal:
        return 0
    try:
        resp = api.get("/farm/targets")
        targets = resp["data"]
        if isinstance(targets, dict):
            targets = targets.get("targets") or []
    except (ServerFault, ConnectionError) as e:
        raise  # 让外层处理退避
    except BizError as e:
        log(f"⚠️ 获取 targets 业务错误: {e.message}")
        return 1  # 小退避

    my_uid = state.get("me", {}).get("user", {}).get("id")
    targets = sorted(
        [t for t in targets if t.get("user_id") != my_uid],
        key=lambda t: t.get("total_lobster", 0),
        reverse=True,
    )

    found = 0
    for t in targets:
        for p in t.get("plots", []):
            if p.get("can_steal"):
                found += 1
                steal_loop(api, cfg, state, t, p)
    return found


# ---------- 主循环 ----------


def resolve_cookie(args) -> str:
    if args.cookie:
        return args.cookie.strip()
    env = os.environ.get("FZ_COOKIE", "").strip()
    if env:
        return env
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cookie.txt")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    return DEFAULT_COOKIE


def main() -> int:
    ap = argparse.ArgumentParser(description="龙虾农场自动种收+偷菜 bot v2")
    ap.add_argument("--cookie", help="fz_lottery 的值（不含 cookie 名）")
    ap.add_argument("--dry-run", action="store_true", help="只读模式，��产生花费")
    ap.add_argument("--once", action="store_true", help="只执行一个周期")
    ap.add_argument("--scan-gap", type=float, default=0.0,
                    help="两次 targets 扫描之间的额外间隔(秒)，默认 0")
    ap.add_argument("--me-refresh", type=float, default=120.0,
                    help="农活/状态最大刷新间隔(秒)")
    ap.add_argument("--reserve", type=int, default=10_000_000, help="始终保留的底金(🦞)")
    ap.add_argument("--guard-renew-ahead", type=float, default=3 * 3600,
                    help="守卫剩余不足该秒数时续费")
    ap.add_argument("--max-steal-per-plot", type=int, default=12,
                    help="同一块地单次扫描最多连偷次数")
    ap.add_argument("--no-steal", action="store_true", help="禁用偷菜")
    ap.add_argument("--no-guard", action="store_true", help="禁用守卫自动续费")
    ap.add_argument("--no-water", action="store_true", help="禁用浇水")
    ap.add_argument("-v", "--verbose", action="store_true", help="每轮农活输出摘要")
    cfg = ap.parse_args()

    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    api = FarmApi(resolve_cookie(cfg))
    log(f"🚀 启动 bot v2 | dry_run={cfg.dry_run} once={cfg.once} "
        f"steal={'off' if cfg.no_steal else 'on'} guard={'off' if cfg.no_guard else 'on'} "
        f"scan_gap={cfg.scan_gap}s")

    state = {"me": None, "balance": 0, "guard_until": 0, "dry_logged": set()}
    farm_due = 0.0
    consecutive_err = 0
    scan_err_backoff = 0.25

    # 心跳统计
    polls = 0
    scan_start = time.monotonic()
    next_heartbeat = scan_start + 45

    while True:
        now = time.time()

        # ---- 农活调度 ----
        if now >= farm_due:
            try:
                farm_due, me = maintain(api, cfg, state)
                consecutive_err = 0
                scan_err_backoff = 0.25
            except AuthExpired as e:
                log(f"❌ {e}。请更换 cookie")
                return 2
            except (ServerFault, ConnectionError) as e:
                log(f"⏳ 农活网络异常: {getattr(e, 'message', e)}，5s 后重试")
                time.sleep(5)
                consecutive_err += 1
                if consecutive_err > 10:
                    log("⛔ 连续农活失败 10 次，建议检查网络或 cookie")
                continue
            continue  # 农活后立刻进入下一轮扫描

        # ---- 偷菜扫描 ----
        if not cfg.no_steal:
            try:
                found = scan_steal(api, cfg, state)
                polls += 1
                consecutive_err = 0
                scan_err_backoff = 0.25
            except RateLimited as e:
                log(f"⏳ 429 限流，休眠 {e.retry_after:.0f}s")
                time.sleep(e.retry_after)
                continue
            except (ServerFault, ConnectionError) as e:
                consecutive_err += 1
                log(f"⏳ 扫描异常: {getattr(e, 'message', e)}，退避 {scan_err_backoff:.1f}s "
                    f"(连续 {consecutive_err} 次)")
                time.sleep(scan_err_backoff)
                scan_err_backoff = min(scan_err_backoff * 2, 15)
                continue
        else:
            # 不偷菜：睡到下一次农活
            nap = max(1, farm_due - time.time())
            time.sleep(nap)
            polls += 1

        # ---- 心跳 ----
        now2 = time.monotonic()
        if now2 >= next_heartbeat:
            elapsed = now2 - scan_start
            rate = polls / elapsed if elapsed > 0 else 0
            guard_ts = state.get("guard_until", 0)
            guard_left = max(0, guard_ts - (state.get("me", {}).get("now") or time.time()))
            log(f"📡 心跳 | 扫描 {polls} 次 | {rate:.2f} req/s | "
                f"余额 {fmt(state['balance'])}🦞 | 守卫剩 {guard_left/3600:.1f}h")
            polls = 0
            scan_start = now2
            next_heartbeat = now2 + 120

        if cfg.scan_gap:
            time.sleep(cfg.scan_gap)

        if cfg.once:
            log("👋 --once 模式结束")
            return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n手动停止")
        sys.exit(130)


# ======================================================================
# 策略说明（数据来自 /farm/me 实测与 JS 逆向）
#
# 1) 无服务器限流：实测 0 间隔 300 连发无 429；瓶颈 ≈网络 RTT。
#    v2 用 http.client keep-alive 将延迟从 ~630ms 降到 ~380ms，
#    0 间隔连续扫描 ≈2.6-3.6 req/s。
# 2) 收益/秒排序 = 金币/秒排序；gold 金龙虾王藤最高（0.0556/s）。
# 3) 满级地(5级)耗时系数 0.6591；浇水再 ×0.7。浇水成本 7.5% 换 30% 时间
#    ⇒ 单位时间产出提升 43%，永远划算。
# 4) 除虫 = 12% 产出，只减半被偷上限（约 3.75%）⇒ 不合算，不做。
# 5) 守卫 = 22.6M🦞/24h 能 100% 防偷 ⇒ 必续费。
# 6) 偷菜次数/金币均不限（limit=0 即不限），发现可偷地块后连偷到上限。
# 7) UA 必须��开 "Python-urllib/3.14" 等 CF 黑名单；本脚本使用 "farm-bot/1.0"。
# ======================================================================
