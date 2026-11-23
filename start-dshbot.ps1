# 启动 DSH 版 QQ 机器人：记忆服务 + DSH qqbot2 + 桥接 + 面板
$ErrorActionPreference = "Continue"

# ---------------------------------------------------------------- 单例锁
# 22:32 出过一次两套并存的故障：两个启动器几乎同时跑，
# 各自都查"桥接还没在跑"，于是各起一个 —— 两个桥各连一次 OneBot，
# 每条消息回两遍。用系统级 Mutex 挡住并发启动。
# 选 Mutex 不选锁文件：进程崩了它自动释放，不会留死锁。
$mutex = $null
try {
    $mutex = New-Object System.Threading.Mutex($false, "Global\QQBotDshbotStart")
    if (-not $mutex.WaitOne(0)) {
        Write-Host "[dshbot] 已有一个启动器在跑，这次跳过"
        exit 0
    }
} catch {
    Write-Host "[dshbot] 互斥锁不可用，继续启动：$_"
}

$botDir = $PSScriptRoot
$cfg = Get-Content (Join-Path $botDir "config.json") -Raw -Encoding UTF8 | ConvertFrom-Json
$dshHome = [string]$cfg.dsh_home
$dshExe = [string]$cfg.dsh_exe
$py = [string]$cfg.bridge_python
$pyPanel = [string]$cfg.panel_python
$keyFile = [string]$cfg.deepseek_key_file
$cmemPort = ([uri]$cfg.cmem_base).Port
$dshPort = ([uri]$cfg.dsh_base).Port
$dshHost = ([uri]$cfg.dsh_base).Host
$panelPort = [int]$cfg.panel_port
$qqExe = [string]$cfg.qq_exe
$snowDir = [string]$cfg.snowluma_dir
$logDir = [string]$cfg.log_dir
if (-not $snowDir) { $snowDir = Join-Path (Split-Path $botDir -Parent) "SnowLuma" }
if (-not $logDir) { $logDir = Join-Path (Split-Path $botDir -Parent) "logs" }
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$svcDir = Join-Path $dshHome "remembers-service"
$svcPy = Join-Path $svcDir ".venv-win\Scripts\python.exe"
$svcData = Join-Path $dshHome "remembers-data"
$biliVenv = Join-Path $dshHome "bili-duty\.venv\Scripts"

# 让 DSH 里的 bili-scroll 用装了 bilibili_api 的 3.12 环境
$env:PATH = "$biliVenv;" + $env:PATH

# 确保 QQ 在跑（SnowLuma 需要 QQ 进程才能拉起 OneBot）
if (-not (Get-Process QQ -ErrorAction SilentlyContinue)) {
    if ($qqExe -and (Test-Path $qqExe)) {
        Write-Host "[dshbot] 启动 QQ 客户端..."
        Start-Process -FilePath $qqExe
        Start-Sleep -Seconds 15
    } else {
        Write-Host "[dshbot] 未配置 qq_exe，跳过启动 QQ"
    }
}

# 确保 SnowLuma 在跑
$snow = Get-CimInstance Win32_Process -Filter "Name='node.exe'" |
    Where-Object { $_.CommandLine -like "*SnowLuma*index.mjs*" }
if (-not $snow) {
    Write-Host "[dshbot] 启动 SnowLuma..."
    $env:SNOWLUMA_ACCEPT_EULA = "1"
    $env:SNOWLUMA_ACCEPT_PRIVACY = "1"
    $snowExe = Join-Path $snowDir "node.exe"
    $snowScript = Join-Path $snowDir "index.mjs"
    if ((Test-Path $snowExe) -and (Test-Path $snowScript)) {
        Start-Process -FilePath $snowExe -ArgumentList $snowScript `
            -WorkingDirectory $snowDir `
            -RedirectStandardOutput (Join-Path $logDir "snowluma.out") `
            -RedirectStandardError (Join-Path $logDir "snowluma.err") -WindowStyle Hidden
        Start-Sleep -Seconds 10
    } else {
        Write-Host "[dshbot] SnowLuma 未找到：$snowDir"
    }
}

# 记忆服务
if (-not (Get-NetTCPConnection -LocalPort $cmemPort -State Listen -ErrorAction SilentlyContinue)) {
    Write-Host "[dshbot] 启动记忆服务..."
    $env:CMEM_DATA_DIR = $svcData
    $env:CMEM_PORT = "$cmemPort"
    $env:CMEM_HOST = "127.0.0.1"
    $env:CMEM_LLM_BASE = "https://api.deepseek.com/v1"
    $env:CMEM_LLM_KEY = (Get-Content $keyFile -Raw).Trim()
    $env:CMEM_LLM_MODEL = "deepseek-chat"
    $env:CMEM_EXTRACT = "1"
    $env:CMEM_INJECT_PATH = "$dshHome\qq-inject.jsonl"
    # 任务的节流读 CMEM_MAIN_CONFIG（schedule / budget），
    # 写提议读 DSH_HOME（persona-roles/state）。两个都不设就会静默退回
    # 代码里的兜底值 —— 关系复盘按 24 小时跑、风格提议落到数据目录旁边，
    # 都是「看起来在跑、其实没照配置走」那类问题。
    $env:DSH_HOME = $dshHome
    $env:CMEM_MAIN_CONFIG = "$botDir\config.json"
    # 直接跑仓库里的代码，不跑 $svcDir 那份拷贝。
    # 那份拷贝要靠手工同步，忘了就一直在跑旧代码 —— 实际已经踩过两次
    # （server.py 的 last_seen_at、extractor.py 的 insight_target，
    # 仓库里"修好了"，线上一直是旧的）。
    # venv 仍然用 $svcDir 里的，数据/配置/密钥都走环境变量。
    $svcCode = Join-Path $botDir "service"
    # 启动前校验：运行目录那份拷贝和仓库是否一致。
    # 不需要"修复"什么 —— 跑的是仓库，但两边不一致说明有人改过运行目录，
    # 或者同步逻辑本身出了问题。那时候要有人知道。
    $checkScript = Join-Path $botDir "scripts\check_deploy.py"
    if (Test-Path $checkScript) {
        $deployOut = & $svcPy $checkScript 2>&1
        if ($LASTEXITCODE -ne 0) {
            Write-Host "[dshbot] 警告：运行目录和仓库不一致"
            $deployOut | Select-Object -First 8 | ForEach-Object { Write-Host "  $_" }
        }
    }
    Start-Process -FilePath $svcPy -ArgumentList "$svcCode\server.py" -WorkingDirectory $svcCode `
        -RedirectStandardOutput "$svcData\cmem.out" `
        -RedirectStandardError "$svcData\cmem.err" -WindowStyle Hidden
    Start-Sleep -Seconds 5
}

# DSH 实例（qqbot2）
if (-not (Get-NetTCPConnection -LocalPort $dshPort -State Listen -ErrorAction SilentlyContinue)) {
    Write-Host "[dshbot] 启动 DSH qqbot2..."
    # -RedirectStandardOutput 每次都截断，重启一次上一次的日志就没了。
    # 排查「某轮怎么没进 L0」的时候，最需要看的就是上一次重启之前那几行，
    # 所以启动前先把旧日志挪走，别盖掉。
    foreach ($name in @("qqbot2.out", "qqbot2.err")) {
        $old = Join-Path $dshHome $name
        if (Test-Path $old) {
            $prev = Join-Path $dshHome ($name + ".prev")
            Move-Item $old $prev -Force
        }
    }
    $env:DSH_HOME = $dshHome
    $env:DEEPSEEK_API_KEY = (Get-Content $keyFile -Raw).Trim()
    Start-Process -FilePath $dshExe `
        -ArgumentList "--profile", "qqbot2", "--no-open", "--host", "$dshHost", "--port", "$dshPort" `
        -RedirectStandardOutput "$dshHome\qqbot2.out" `
        -RedirectStandardError "$dshHome\qqbot2.err" `
        -WindowStyle Hidden
    for ($i = 0; $i -lt 120; $i++) {
        Start-Sleep -Seconds 1
        if (Get-NetTCPConnection -LocalPort $dshPort -State Listen -ErrorAction SilentlyContinue) { break }
    }
}

if (-not (Get-NetTCPConnection -LocalPort $dshPort -State Listen -ErrorAction SilentlyContinue)) {
    Write-Host "[dshbot] DSH 实例没起来，看 $dshHome\qqbot2.err"
    exit 1
}
Write-Host "[dshbot] DSH 实例在 ${dshHost}:$dshPort"

# 桥接
$bridge = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -like "*$botDir\bridge.py*" }
if (-not $bridge) {
    $env:DSH_HOME = $dshHome
    Start-Process -FilePath $py -ArgumentList "$botDir\bridge.py" -WorkingDirectory $botDir `
        -RedirectStandardOutput "$logDir\bridge.out" -RedirectStandardError "$logDir\bridge.err" -WindowStyle Hidden
    Write-Host "[dshbot] 桥接已启动"
} else {
    Write-Host "[dshbot] 桥接已在运行 (pid $($bridge.ProcessId))"
}

# 面板
if (-not (Get-NetTCPConnection -LocalPort $panelPort -State Listen -ErrorAction SilentlyContinue)) {
    Start-Process -FilePath $pyPanel -ArgumentList "$botDir\panel.py" -WorkingDirectory $botDir `
        -RedirectStandardOutput "$logDir\panel.out" -RedirectStandardError "$logDir\panel.err" -WindowStyle Hidden
    Write-Host "[dshbot] 面板已启动: http://127.0.0.1:$panelPort/"
} else {
    Write-Host "[dshbot] 面板已在运行: http://127.0.0.1:$panelPort/"
}

# 释放单例锁
try { if ($mutex) { $mutex.ReleaseMutex(); $mutex.Dispose() } } catch { }
