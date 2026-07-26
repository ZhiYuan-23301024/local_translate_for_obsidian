#!/data/data/com.termux/files/usr/bin/bash
# MTranServer + 代理 一键启动脚本 (单任务/低功耗模式)

WORKDIR="/data/data/com.termux/files/home/MyProject/MyTranslate"
cd "$WORKDIR" || exit 1

echo "=== 启动本地翻译服务栈 (单任务模式) ==="

# 1. 启动 MTranServer（端口 8080）
if pgrep -f "mtranserver" >/dev/null; then
  echo "[✓] MTranServer 已在运行"
else
  echo "[+] 启动 MTranServer (单线程模式)..."
  # 关键改动：限制 Node.js 线程池和 MTranServer 工作进程数为 1
  # 这样能大幅减少 htop 里的线程数，且不影响划词翻译速度
  export UV_THREADPOOL_SIZE=1
  export MT_TRAN_WORKERS=1

  nohup npx mtranserver@latest --host 127.0.0.1 --port 8080 \
    >mtran.log 2>&1 &
  echo "    MTranServer PID: $!"
fi

# 2. 启动 Flask 代理（端口 8081）
if pgrep -f "mtran_proxy.py" >/dev/null; then
  echo "[✓] 翻译代理已在运行"
else
  echo "[+] 启动翻译代理 ..."
  PYTHONUNBUFFERED=1 nohup python mtran_proxy.py >proxy.log 2>&1 &
  echo "    代理 PID: $!"
fi

# 3. 预热翻译模型（避免首次划词慢）
echo "[+] 预热 en->zh 翻译模型 ..."
curl -s -X POST http://127.0.0.1:8080/translate \
  -H "Content-Type: application/json" \
  -d '{"from":"en","to":"zh","text":"hello"}' >/dev/null &&
  echo "    [✓] 预热完成"

echo "=== 启动完成 ==="
echo "API 地址: http://127.0.0.1:8081/v1/chat/completions"
