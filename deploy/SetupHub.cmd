@echo off
set "ZY_HUB_SETUP=%~dp0ZhongYuHub.exe"
powershell -NoProfile -Command "Start-Process -FilePath $env:ZY_HUB_SETUP -ArgumentList '--open-setup' -Verb RunAs"
