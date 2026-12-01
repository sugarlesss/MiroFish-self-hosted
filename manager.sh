#!/usr/bin/env bash

cd -- "$(dirname -- "${BASH_SOURCE[0]}")" || exit 1

if ! docker compose version >/dev/null 2>&1; then
    printf '需要 Docker 和 Docker Compose。请检查 Docker Desktop 是否已安装。\n' >&2
    exit 1
fi

if ! docker info --format '{{.ServerVersion}}' >/dev/null 2>&1; then
    printf '无法连接 Docker。请启动 Docker Desktop，或检查当前 Docker context。\n' >&2
    exit 1
fi

if [[ ! -f .env ]]; then
    printf '缺少 .env。请复制 .env.example 为 .env，并填写模型配置。\n' >&2
    exit 1
fi

start_services() {
    local binding

    if ! docker compose up -d --wait "$@"; then
        printf '启动失败。可选择「查看最近的日志」排查。\n' >&2
    elif binding=$(docker compose port web 8080) && [[ -n "$binding" ]]; then
        printf 'MiroFish 已就绪。访问地址：http://localhost:%s\n' "${binding##*:}"
    else
        printf '容器已启动，但无法读取 Web 端口。可选择「查看状态」。\n' >&2
    fi
}

while true; do
    printf '\n'
    printf '%s\n' 'MiroFish 服务管理' \
        '1) 启动服务' \
        '2) 停止服务' \
        '3) 查看状态' \
        '4) 查看最近的日志' \
        '5) 重新构建并启动' \
        '0) 退出菜单'

    if ! IFS= read -r -p '请选择 [0–5]：' choice; then
        break
    fi

    case "$choice" in
        1) start_services ;;
        2)
            if docker compose stop; then
                printf 'MiroFish 已停止，数据卷已保留。\n'
            fi
            ;;
        3) docker compose ps --all ;;
        4) docker compose logs --tail 80 ;;
        5) start_services --build ;;
        0) break ;;
        *) printf '请输入 0 到 5。\n' ;;
    esac
done
