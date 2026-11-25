# 注册「登录时自启」计划任务：用 pythonw.exe（无控制台窗口）在后台跑 localdigest 托盘。
# 用法：powershell -ExecutionPolicy Bypass -File install-task.ps1
$ErrorActionPreference = "Stop"

$root = $PSScriptRoot
$pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $pythonw)) {
    throw "找不到 $pythonw —— 请先在项目根目录建好 .venv（python -m venv .venv 并安装依赖）"
}

$action  = New-ScheduledTaskAction -Execute $pythonw -Argument "-m localdigest" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)

Register-ScheduledTask -TaskName "LocalDigest" -Action $action -Trigger $trigger `
    -Settings $settings -RunLevel Highest -Force `
    -Description "LocalDigest 本地 IM 摘要工具开机自启（托盘 + 网页 + 扫描/LLM/推送）"

Write-Host "已注册计划任务 LocalDigest（登录时自启）。"
Write-Host "如需立即运行某用户环境，注销重登，或手动：Start-ScheduledTask -TaskName LocalDigest"