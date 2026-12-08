param(
    [switch]$Install,
    [switch]$Uninstall,
    [switch]$Status
)

$RunKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
$EntryName = "NekoPcMcp"
$VbsPath = Join-Path $PSScriptRoot "start_silent.vbs"
$CommandValue = "wscript.exe `"$VbsPath`""

if ($Install) {
    if (-not (Test-Path $VbsPath)) {
        Write-Error "Missing start_silent.vbs at $VbsPath"
        exit 1
    }
    Set-ItemProperty -Path $RunKey -Name $EntryName -Value $CommandValue
    Write-Output "Installed HKCU autostart entry '$EntryName': $CommandValue"
    exit 0
}

if ($Uninstall) {
    if (Get-ItemProperty -Path $RunKey -Name $EntryName -ErrorAction SilentlyContinue) {
        Remove-ItemProperty -Path $RunKey -Name $EntryName
        Write-Output "Removed HKCU autostart entry '$EntryName'."
    } else {
        Write-Output "Autostart entry '$EntryName' is not present."
    }
    exit 0
}

$current = Get-ItemProperty -Path $RunKey -Name $EntryName -ErrorAction SilentlyContinue
if ($null -ne $current -and $null -ne $current.$EntryName) {
    Write-Output "Autostart ENABLED: $($current.$EntryName)"
} else {
    Write-Output "Autostart DISABLED"
}
