# SPDX-License-Identifier: MIT  (see LICENSE)
<#
  Installs, updates or removes "export_iphone_messages" for the current Windows user.

  Install or update (paste into PowerShell, no admin needed):
      irm https://raw.githubusercontent.com/leducjjr/export_iphone_messages/main/install.ps1 | iex

  It installs Python if needed (with winget), offers to install Apple Devices, downloads the script
  into a folder you choose, adds Start-menu and desktop shortcuts, and can schedule a daily export.
  Running it again updates the script. It never changes or deletes your exports.

  To remove it: run the same command and answer U at the first question.
#>

# 'Continue': in Windows PowerShell 5.1, a native program writing to stderr would otherwise stop the script.
$ErrorActionPreference = 'Continue'
$Repo     = 'leducjjr/export_iphone_messages'
$Raw      = "https://raw.githubusercontent.com/$Repo/main"
$Files    = @('export_iphone_messages.py', 'export_iphone_messages.bat', 'conversation_categories.example.csv', 'logo.ico')
$TaskName = 'iPhone Messages export'
$AppName  = 'iPhone Messages export'

function Say($text, $color = 'Gray') { Write-Host $text -ForegroundColor $color }
function Step($text) { Write-Host ''; Write-Host "== $text" -ForegroundColor Cyan }
function Ask($question, $default = 'y') {
    $hint = if ($default -eq 'y') { '[Y/n]' } else { '[y/N]' }
    $a = Read-Host "$question $hint"
    if (-not $a) { $a = $default }
    return ($a.Trim().ToLower().StartsWith('y'))
}
function ShellFolder($name) {
    # Real locations of Documents, Desktop and Start Menu (they may be redirected to OneDrive).
    (Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders').$name
}

function PyArgs($p) { if ($p -like '*\py.exe') { return @('-3') } else { return @() } }   # the py launcher wants -3

function Find-Python {
    # Returns the path of a Python launcher or interpreter that is 3.9 or newer, or $null.
    $candidates = @()
    foreach ($n in 'py', 'python') {
        $c = Get-Command $n -ErrorAction SilentlyContinue
        if ($c) { $candidates += $c.Source }
    }
    $candidates += "$env:LOCALAPPDATA\Programs\Python\Launcher\py.exe", "$env:WINDIR\py.exe"
    foreach ($p in $candidates) {
        if (-not $p -or -not (Test-Path $p) -or $p -like '*WindowsApps*') { continue }   # skip the Store stub
        $v = & $p @(PyArgs $p) -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($v -match '^(\d+)\.(\d+)') {
            if ([int]$Matches[1] -gt 3 -or ([int]$Matches[1] -eq 3 -and [int]$Matches[2] -ge 9)) { return $p }
        }
    }
    return $null
}

function New-AppShortcut($path, $target, $arguments, $workdir, $icon) {
    try {
        $shell = New-Object -ComObject WScript.Shell
        $lnk = $shell.CreateShortcut($path)
        $lnk.TargetPath = $target
        if ($arguments) { $lnk.Arguments = $arguments }
        if ($workdir) { $lnk.WorkingDirectory = $workdir }
        if ($icon) { $lnk.IconLocation = "$icon,0" }
        $lnk.Save()
        return $true
    } catch {
        return $false    # e.g. PowerShell is restricted on this PC; fall back below
    }
}

function Add-Shortcuts($folder) {
    $menu = Join-Path (ShellFolder 'Programs') $AppName
    $desk = ShellFolder 'Desktop'
    New-Item -ItemType Directory -Force -Path $menu | Out-Null
    $bat = Join-Path $folder 'export_iphone_messages.bat'
    $ico = Join-Path $folder 'logo.ico'
    $archive = Join-Path $folder 'exports\index.html'
    $ok = $true
    foreach ($where in $menu, $desk) {
        $ok = (New-AppShortcut (Join-Path $where 'Export iPhone Messages.lnk') $bat '' $folder $ico) -and $ok
        $ok = (New-AppShortcut (Join-Path $where 'iPhone Messages archive.lnk') $archive '' $folder $ico) -and $ok
    }
    if (-not $ok) {
        # Plain-text internet shortcuts always work: they open the archive in the browser.
        foreach ($where in $menu, $desk) {
            $url = 'file:///' + ($archive -replace '\\', '/')
            Set-Content -Path (Join-Path $where 'iPhone Messages archive.url') -Encoding ASCII `
                -Value "[InternetShortcut]`r`nURL=$url`r`nIconFile=$ico`r`nIconIndex=0"
        }
        Say "Added an 'iPhone Messages archive' shortcut. To run an export, double-click export_iphone_messages.bat in $folder." Yellow
    } else {
        Say "Added 'Export iPhone Messages' and 'iPhone Messages archive' to the Start menu and the desktop." Green
    }
}

function Remove-App {
    Step 'Removing iPhone Messages export'
    $folder = Read-Host 'Folder it was installed in (press Enter for the default)'
    if (-not $folder) { $folder = Join-Path (ShellFolder 'Personal') 'iPhone Messages Export' }
    Say "This removes the program files, shortcuts and the daily schedule. Your exports in $folder\exports are KEPT." Yellow
    if (-not (Ask 'Continue?' 'n')) { return }
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Say 'Daily schedule removed.'
    }
    $menu = Join-Path (ShellFolder 'Programs') $AppName
    if (Test-Path $menu) { Remove-Item -Recurse -Force $menu }
    foreach ($n in 'Export iPhone Messages.lnk', 'iPhone Messages archive.lnk', 'iPhone Messages archive.url') {
        $p = Join-Path (ShellFolder 'Desktop') $n
        if (Test-Path $p) { Remove-Item -Force $p }
    }
    foreach ($f in $Files) {
        $p = Join-Path $folder $f
        if (Test-Path $p) { Remove-Item -Force $p }
    }
    Say "Removed. Your exports are still in $folder\exports. Python and Apple Devices were left installed." Green
}

# ------------------------------------------------------------------------------------------- start
Say ''
Say 'iPhone Messages export: installer' White
Say 'Exports your iPhone Messages from a local backup into a searchable archive on this PC.'
$choice = Read-Host 'Install or update (I), or uninstall (U)? [I/u]'
if ($choice -and $choice.Trim().ToLower().StartsWith('u')) { Remove-App; return }

# ---- 1. Python
Step 'Python'
$py = Find-Python
if ($py) {
    Say "Found Python: $py" Green
} else {
    Say 'Python 3.9 or newer is needed. It will be installed for your user only, with winget.'
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Say 'winget is not available. Install Python from https://www.python.org/downloads/windows/ (tick "Add python.exe to PATH"), then run this installer again.' Red
        return
    }
    if (-not (Ask 'Install Python now?')) { return }
    winget install --id Python.Python.3.13 -e --scope user --silent --accept-package-agreements --accept-source-agreements
    $py = Find-Python
    if (-not $py) {
        Say 'Python was installed but this window cannot see it yet. Close PowerShell, open a new one, and run the installer again.' Yellow
        return
    }
    Say "Python ready: $py" Green
}

# ---- 2. Apple Devices (makes the iPhone backup)
Step 'Apple Devices'
$apple = Get-AppxPackage -Name 'AppleInc.AppleDevices*' -ErrorAction SilentlyContinue
$itunes = Get-AppxPackage -Name 'AppleInc.iTunes*' -ErrorAction SilentlyContinue
if ($apple) {
    Say 'Apple Devices is installed.' Green
} elseif ($itunes) {
    Say 'iTunes is installed; its backups work too.' Green
} else {
    Say "Apple's free Apple Devices app makes the iPhone backup that this tool reads."
    if (Ask 'Install Apple Devices from the Microsoft Store now?') {
        winget install 9NP83LWLPZ9K --source msstore --accept-package-agreements --accept-source-agreements
    } else {
        Say 'You can install it later from the Microsoft Store (search for Apple Devices, publisher Apple Inc.).'
    }
}

# ---- 3. Program folder and files
Step 'Program folder'
$default = Join-Path (ShellFolder 'Personal') 'iPhone Messages Export'
Say 'The script and your exports (the archive, photos and daily folders) will live in this folder.'
Say "A OneDrive folder works well if you want to open the archive on other PCs."
$folder = Read-Host "Folder (press Enter for $default)"
if (-not $folder) { $folder = $default }
$folder = $folder.Trim().Trim('"')
New-Item -ItemType Directory -Force -Path $folder | Out-Null
$updating = Test-Path (Join-Path $folder 'export_iphone_messages.py')
foreach ($f in $Files) {
    $src = if ($f -eq 'logo.ico') { "$Raw/docs/images/logo.ico" } else { "$Raw/$f" }
    try {
        Invoke-WebRequest -UseBasicParsing -Uri $src -OutFile (Join-Path $folder $f) -ErrorAction Stop
    } catch {
        Say "Could not download $f from GitHub: $($_.Exception.Message). Check the internet connection and try again." Red
        return
    }
}
if ($updating) { Say "Updated the script in $folder. Your exports were not touched." Green }
else { Say "Installed into $folder" Green }

# ---- 4. Shortcuts
Step 'Shortcuts'
Add-Shortcuts $folder

# ---- 5. Daily schedule
Step 'Daily export'
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Say "A daily export is already scheduled ('$TaskName' in Task Scheduler); it was left as is." Green
} elseif (Ask 'Run the export automatically every day?') {
    $time = Read-Host 'At what time? (press Enter for 9:00 PM)'
    if (-not $time) { $time = '9:00 PM' }
    $bat = Join-Path $folder 'export_iphone_messages.bat'
    $action = New-ScheduledTaskAction -Execute $bat -Argument '--scheduled' -WorkingDirectory $folder
    $trigger = New-ScheduledTaskTrigger -Daily -At $time
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 2)
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
        -Description 'Daily export of iPhone Messages from the local backup' | Out-Null
    Say "Scheduled every day at $time. If the PC is off then, it runs the next time it can." Green
}

# ---- 6. First export
Step 'First export'
$script = Join-Path $folder 'export_iphone_messages.py'
$list = (& $py @(PyArgs $py) $script --list-backups 2>&1 | Out-String)
if ($list -match 'unencrypted') {
    Say 'An iPhone backup was found.' Green
    if (Ask 'Run the first export now? (It can take a few minutes.)') {
        & $py @(PyArgs $py) $script --output-root (Join-Path $folder 'exports')
        $index = Join-Path $folder 'exports\index.html'
        if (Test-Path $index) { Start-Process $index }
    }
} elseif ($list -cmatch 'ENCRYPTED') {
    Say ('The iPhone backup is encrypted, and this tool can only read unencrypted backups. In Apple Devices, untick ' +
         '"Encrypt local backup", click Back Up Now, then run the export. To keep an encrypted backup as well, see ' +
         'https://github.com/leducjjr/export_iphone_messages#encrypted-backups') Yellow
} else {
    Say ('No iPhone backup yet. Connect the iPhone, open Apple Devices, choose "Back up all of the data on your ' +
         'iPhone to this PC" with encryption OFF, and click Back Up Now. Then use the "Export iPhone Messages" shortcut.') Yellow
}

Say ''
Say 'Done. To update later, run the same install command again.' White
