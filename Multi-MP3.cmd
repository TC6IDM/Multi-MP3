@echo off
rem Double-click: starts Multi-MP3, with an icon by the clock. See tray.ps1.
start "" powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0tray.ps1"
