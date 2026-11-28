@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================================
echo   glic-win  ^|  Chrome Gemini 侧边栏地区限制修复
echo ============================================================
echo.

if "%~1"=="" goto :menu
python glic_win.py %*
goto :done

:menu
echo   [1] 体检（只读，不改任何东西）
echo   [2] 一键修复（会关闭 Chrome）
echo   [3] 解锁还原
echo   [4] 创建桌面快捷方式
echo   [0] 退出
echo.
set /p choice=请选择: 

if "%choice%"=="1" python glic_win.py doctor
if "%choice%"=="2" python glic_win.py apply
if "%choice%"=="3" python glic_win.py unlock
if "%choice%"=="4" python glic_win.py shortcut
if "%choice%"=="0" goto :done
goto :done

:done
echo.
if "%~1"=="" pause
endlocal
