# 注销 LocalDigest 开机自启计划任务。
# 用法：powershell -ExecutionPolicy Bypass -File uninstall-task.ps1
$ErrorActionPreference = "SilentlyContinue"
Unregister-ScheduledTask -TaskName "LocalDigest" -Confirm:$false
Unregister-ScheduledTask -TaskName "LocalDigest-CalDAV" -Confirm:$false
if (-not $?) {
    Write-Host "计划任务 LocalDigest 不存在或已注销。"
} else {
    Write-Host "已注销计划任务 LocalDigest。"
}