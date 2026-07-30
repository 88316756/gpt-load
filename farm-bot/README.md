# 龙虾农场挂机 bot（自托管运行包）

`fanzisima.xyz` 龙虾农场的自动种收 + 偷菜 + 守卫续费脚本。这是一个**需要 7x24 常驻运行的长进程**，因此不能跑在 Vercel Serverless 上——本目录提供了 Docker / docker-compose / systemd 三种在你自己服务器（VPS、树莓派、家里的机器等）上常驻的方案。

## 特点

- 纯 Python 标准库实现，**零第三方依赖**，Python 3.7+ 即可运行。
- keep-alive 长连接，偷菜扫描约 2.6–3.6 req/s。
- 农活按成熟时间精确调度，守卫自动续费，429 自动退避。

## 1. 准备 Cookie

登录 `fanzisima.xyz` 后，从浏览器开发者工具的 Cookie 里复制 `fz_lottery` 的**值**（不含 `fz_lottery=` 前缀）。

```bash
cp .env.example .env
# 编辑 .env，把 FZ_COOKIE 填成你的 cookie 值
```

> Cookie 优先级：命令行 `--cookie` > 环境变量 `FZ_COOKIE` > 同目录 `cookie.txt` > 脚本内置默认值。
> 内置默认值会过期，请务必换成你自己的。

## 2. 先干跑验证（强烈推荐）

只读模式，不产生任何花费，确认能连上、能读到账号状态：

```bash
python3 farm_bot.py --dry-run --once -v
```

## 3A. 用 Docker Compose 常驻（推荐）

```bash
cp .env.example .env   # 填好 FZ_COOKIE
docker compose up -d --build
docker compose logs -f          # 看实时日志
docker compose down             # 停止
```

`restart: unless-stopped` 保证宿主机重启 / 容器崩溃后自动拉起。

## 3B. 用纯 Docker

```bash
docker build -t farm-bot .
docker run -d --name farm-bot --restart unless-stopped \
  -e FZ_COOKIE="你的cookie值" \
  -e BOT_ARGS="--reserve 20000000 -v" \
  farm-bot
docker logs -f farm-bot
```

## 3C. 用 systemd 常驻（裸机 / VPS）

```bash
sudo mkdir -p /opt/farm-bot
sudo cp farm_bot.py /opt/farm-bot/
sudo cp .env.example /opt/farm-bot/.env   # 编辑填好 FZ_COOKIE 和可选 BOT_ARGS
sudo useradd -r -s /usr/sbin/nologin botuser || true
sudo chown -R botuser:botuser /opt/farm-bot

sudo cp farm-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now farm-bot
sudo systemctl status farm-bot
journalctl -u farm-bot -f          # 看实时日志
```

## 3D. 直接前台跑（临时测试用）

```bash
chmod +x run.sh
./run.sh            # 自动加载 .env
# 或者
FZ_COOKIE="你的cookie" python3 farm_bot.py -v
```

## 常用参数

| 参数 | 说明 | 默认 |
| --- | --- | --- |
| `--dry-run` | 只读模式，不花钱 | 关 |
| `--once` | 只执行一个周期后退出 | 关 |
| `--reserve N` | 始终保留的底金(🦞) | 10,000,000 |
| `--me-refresh S` | 状态/农活最大刷新间隔(秒) | 120 |
| `--guard-renew-ahead S` | 守卫剩余不足该秒数时续费 | 10800 |
| `--max-steal-per-plot N` | 单块地单次扫描最多连偷次数 | 12 |
| `--no-steal` | 禁用偷菜 | 关 |
| `--no-guard` | 禁用守卫自动续费 | 关 |
| `--no-water` | 禁用浇水 | 关 |
| `-v, --verbose` | 每轮农活输出摘要 | 关 |

在 Docker / systemd 里，这些参数通过 `.env` 的 `BOT_ARGS` 传入，例如：

```
BOT_ARGS=--reserve 20000000 -v
```

## 日志

- 脚本会把日志同时打到 stdout 和脚本同目录的 `farm_bot.log`。
- Docker：用 `docker compose logs -f` / `docker logs -f farm-bot` 查看，已配置日志轮转（单文件 10MB，最多 3 个）。
- systemd：用 `journalctl -u farm-bot -f` 查看。

## 安全提示

- Cookie 等价于你的登录凭证，**不要提交 `.env` / `cookie.txt` 到 git**，也不要分享给他人。
- 该脚本仅供学习研究；请自行评估目标站点的使用条款与风险。
