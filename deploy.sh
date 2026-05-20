#!/bin/bash

# ============================================
# GPT-Load Docker 一键部署脚本
# ============================================

set -e

# 颜色定义
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# 配置变量
CONTAINER_NAME="gpt-load"
IMAGE_NAME="ghcr.io/tbphp/gpt-load:latest"
PORT="${PORT:-3001}"
DATA_DIR="${DATA_DIR:-$(pwd)/gpt-load-data}"

# 生成随机 AUTH_KEY (32位)
generate_auth_key() {
    if command -v openssl &> /dev/null; then
        openssl rand -hex 16
    else
        cat /dev/urandom | tr -dc 'a-zA-Z0-9' | fold -w 32 | head -n 1
    fi
}

echo -e "${BLUE}"
echo "============================================"
echo "       GPT-Load Docker 一键部署脚本"
echo "============================================"
echo -e "${NC}"

# 检查 Docker 是否安装
echo -e "${YELLOW}[1/5] 检查 Docker 环境...${NC}"
if ! command -v docker &> /dev/null; then
    echo -e "${RED}Docker 未安装，正在自动安装...${NC}"
    curl -fsSL https://get.docker.com | sh
    sudo systemctl start docker
    sudo systemctl enable docker
    echo -e "${GREEN}Docker 安装完成${NC}"
else
    echo -e "${GREEN}Docker 已安装: $(docker --version)${NC}"
fi

# 检查 Docker 服务是否运行
if ! docker info &> /dev/null; then
    echo -e "${RED}Docker 服务未运行，正在启动...${NC}"
    sudo systemctl start docker
fi

# 创建数据目录
echo -e "${YELLOW}[2/5] 创建数据目录...${NC}"
mkdir -p "$DATA_DIR"
echo -e "${GREEN}数据目录: $DATA_DIR${NC}"

# 生成或读取 AUTH_KEY
AUTH_KEY_FILE="$DATA_DIR/.auth_key"
if [ -f "$AUTH_KEY_FILE" ]; then
    AUTH_KEY=$(cat "$AUTH_KEY_FILE")
    echo -e "${GREEN}使用已存在的 AUTH_KEY${NC}"
else
    AUTH_KEY=$(generate_auth_key)
    echo "$AUTH_KEY" > "$AUTH_KEY_FILE"
    chmod 600 "$AUTH_KEY_FILE"
    echo -e "${GREEN}已生成新的 AUTH_KEY${NC}"
fi

# 停止并删除旧容器（如果存在）
echo -e "${YELLOW}[3/5] 清理旧容器...${NC}"
if docker ps -a --format '{{.Names}}' | grep -q "^${CONTAINER_NAME}$"; then
    docker stop "$CONTAINER_NAME" 2>/dev/null || true
    docker rm "$CONTAINER_NAME" 2>/dev/null || true
    echo -e "${GREEN}已清理旧容器${NC}"
else
    echo -e "${GREEN}无需清理${NC}"
fi

# 拉取最新镜像
echo -e "${YELLOW}[4/5] 拉取最新镜像...${NC}"
docker pull "$IMAGE_NAME"

# 启动容器
echo -e "${YELLOW}[5/5] 启动容器...${NC}"
docker run -d \
    --name "$CONTAINER_NAME" \
    -p "$PORT:3001" \
    -e AUTH_KEY="$AUTH_KEY" \
    -e TZ=Asia/Shanghai \
    -v "$DATA_DIR":/app/data \
    --restart unless-stopped \
    "$IMAGE_NAME"

# 等待服务启动
echo -e "${YELLOW}等待服务启动...${NC}"
sleep 3

# 检查容器状态
if docker ps --format '{{.Names}}' | grep -q "^${CONTAINER_NAME}$"; then
    # 获取服务器 IP
    SERVER_IP=$(hostname -I | awk '{print $1}' 2>/dev/null || echo "localhost")
    
    echo -e "${GREEN}"
    echo "============================================"
    echo "         部署成功！"
    echo "============================================"
    echo -e "${NC}"
    echo -e "${BLUE}访问信息：${NC}"
    echo -e "  Web 管理界面: ${GREEN}http://${SERVER_IP}:${PORT}${NC}"
    echo -e "  API 代理地址: ${GREEN}http://${SERVER_IP}:${PORT}/proxy${NC}"
    echo ""
    echo -e "${BLUE}登录密钥 (AUTH_KEY):${NC}"
    echo -e "  ${GREEN}${AUTH_KEY}${NC}"
    echo ""
    echo -e "${YELLOW}请妥善保存此密钥！密钥已保存至: ${AUTH_KEY_FILE}${NC}"
    echo ""
    echo -e "${BLUE}常用命令：${NC}"
    echo "  查看日志:   docker logs -f $CONTAINER_NAME"
    echo "  重启服务:   docker restart $CONTAINER_NAME"
    echo "  停止服务:   docker stop $CONTAINER_NAME"
    echo "  更新服务:   重新运行此脚本"
    echo "============================================"
else
    echo -e "${RED}容器启动失败，请检查日志:${NC}"
    docker logs "$CONTAINER_NAME"
    exit 1
fi
