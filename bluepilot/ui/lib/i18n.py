"""Lightweight translation layer for the raylib UI.

The Qt UI reads compiled .qm files according to ``LanguageSetting``.  The raylib
UI has no Qt dependency, so this module reuses the existing ``main_*.ts``
translation sources plus a BluePilot-specific dictionary and exposes ``tr()``.
It degrades cleanly to English when no translation is available.
"""

from __future__ import annotations

import os
import re
from collections import OrderedDict
from functools import lru_cache

PARAM_KEY = "LanguageSetting"
DEFAULT_LANGUAGE = "main_en"
# Resolve relative to the repo (works on comma 3 where cwd is /data/openpilot
# and on PC preview/regression runs); override with BP_UI_TRANSLATIONS_DIR.
UI_ROOT = os.environ.get("BP_UI_TRANSLATIONS_DIR") or os.path.normpath(
  os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "selfdrive", "ui", "translations")
)

_UI_LANG_CACHE: str | None = None

# BluePilot / raylib-specific translations not present in the Qt .ts catalog.
ZH_DICT: dict[str, str] = {
    # generic
    "X": "关闭",
    "Back": "返回",
    "Close": "关闭",
    "Cancel": "取消",
    "OK": "确定",
    "Yes": "是",
    "No": "否",
    "Run": "执行",
    "VIEW": "查看",
    "View Log": "查看日志",
    "View Error": "查看错误",
    "N/A": "不可用",
    "Reset": "重置",
    "Select": "选择",
    "Are you sure you want to run this command?": "确定要执行此命令吗？",
    "Refresh": "刷新",
    "Stop": "停止",
    "Confirm": "确认",
    "Language": "语言",
    "English": "英文",
    "中文（简体）": "中文（简体）",
    # settings sidebar
    "Device": "设备",
    "Network": "网络",
    "Toggles": "开关",
    "Software": "软件",
    "Firehose": "刷机",
    "Developer": "开发者",
    "BluePilot": "BluePilot",
    "Statistics": "系统统计",
    "Utilities": "实用工具",
    "Trip Statistics": "行程统计",
    # tabs / groups
    "Vehicle": "车辆",
    "Preferences": "偏好设置",
    "Tuning": "调校",
    "System": "系统",
    "Vehicle Selection": "车型选择",
    "System Preferences": "系统偏好",
    "Visual Onroad Preferences": "行车视觉偏好",
    "Cluster Preferences": "仪表盘偏好",
    "Lateral Controls": "横向控制",
    "Vehicle & System Status": "车辆与系统状态",
    "Diagnostics": "诊断",
    "Viewers": "查看器",
    "Utility Commands": "实用命令",
    # BluePilot parameters (title + description)
    "Vehicle Model": "车型",
    "Forces the fingerprint for the selected vehicle so it exits Dashcam Mode and can drive.":
        "强制使用所选车型指纹，使其退出行车记录仪模式并可以驾驶。",
    "Vehicle Supports Hybrid Drive": "车辆支持混动驱动",
    "Enable hybrid powertrain data handling for this vehicle.": "为此车辆启用混动动力总成数据处理。",
    "Custom Model Path Color": "模型路径颜色",
    "Choose the BluePilot model path color, or Stock for throttle-based coloring.":
        "选择 BluePilot 模型路径颜色；选择 Stock 则按油门着色。",
    "Show Animated Steer Angle Icon": "显示动态转向角图标",
    "Animates Comma icon based on steering angle.": "根据转向角动态显示 comma 图标。",
    "Show Radar Lead Vehicle Overlay": "显示雷达前车叠加层",
    "Displays radar data lead vehicle overlay.": "显示基于雷达数据的前车叠加层。",
    "Radar Lead Vehicle Overlay Size": "雷达前车叠加层尺寸",
    "Adjusts the size of the radar lead vehicle overlay.": "调整雷达前车叠加层的尺寸。",
    "Show Hybrid Electric Data Overlays": "显示混动电动数据叠加层",
    "Displays hybrid electric vehicle data.": "显示混动电动车数据。",
    "Hybrid Drive Gauge Size": "混动驱动仪表尺寸",
    "Adjusts the size of the hybrid drive gauge.": "调整混动驱动仪表的尺寸。",
    "Show Hybrid Battery Data Overlays": "显示混动电池数据叠加层",
    "Displays hybrid battery data.": "显示混动电池数据。",
    "Hide Steer Saturated Alerts": "隐藏转向饱和提示",
    "Hide steer saturated alerts.": "隐藏转向饱和提示。",
    "Show Standstill Timer": "显示静止计时器",
    "Displays a timer when the vehicle is in standstill.": "车辆静止时显示计时器。",
    "Show Blindspot Indicators": "显示盲区指示",
    "Displays blindspot indicators on the road model.": "在道路模型上显示盲区指示。",
    "Show Stop Indicator Overlay": "显示停车指示叠加层",
    "Displays a stop indicator overlay when it detects a stop point.": "检测到停车点时显示停车指示叠加层。",
    "Show G-Force Meter": "显示 G 值表",
    "Displays a g-force meter when onroad.": "行车时显示加速度（G 值）表。",
    "Show Wide Camera at Low Speed": "低速时显示广角摄像头",
    "Show the wide camera at low speed.": "低速时显示广角摄像头画面。",
    "Show Brake Status": "显示刹车状态",
    "Changes the speed color to red when the brake is pressed.": "踩刹车时将车速变为红色。",
    "Show Hands-Free UI (On Supported Vehicles)": "显示免手持界面（支持的车型）",
    "Sends necessary messages for Hands-Free interface.": "发送免手持界面所需的消息。",
    "Send Lane Departure Signals to Vehicle": "向车辆发送车道偏离信号",
    "Send openpilot lane departure signals for native cluster alerts.": "发送 openpilot 车道偏离信号以触发原厂仪表提示。",
    "Send Driver Monitor Signals": "发送驾驶员监测信号",
    "Send driver monitor notice signals to the vehicle for native cluster alerts.":
        "向车辆发送驾驶员监测提示信号以触发原厂仪表提示。",
    "Enable Human Turn Detection": "启用人工转向检测",
    "Reset steering so you don't fight the wheel making manual turns.": "人工转弯时重置转向，避免与方向盘较劲。",
    "Human Turn Trigger Angle": "人工转向触发角度",
    "Steering angle threshold for detecting a manual turn (degrees). Default 10°.":
        "检测人工转弯的方向盘转角阈值（度），默认 10°。",
    "Human Turn Zero-Torque Hold": "人工转向零输出保持",
    "Frames to keep resetting steering after releasing the wheel (20 Hz; 10 frames = 0.5 s).":
        "松开方向盘后继续保持零转向输出的帧数（20 Hz，10 帧 = 0.5 秒，默认 10）。",
    " frames": " 帧",
    "Enable Advanced Lane Positioning": "启用高级车道定位",
    "Allows custom lane positioning and lanefull.": "允许自定义车道内位置及完整车道模式。",
    "Enable Legacy Style Lanefull Mode": "启用旧版完整车道模式",
    "Enables auto lanefull mode similar to legacy sunnypilot.": "启用类似旧版 sunnypilot 的自动完整车道模式。",
    "Enable High Curvature Mode": "启用大曲率模式",
    "Enables dedicated tuning when driving through high curvature curves.": "通过大曲率弯道时启用专用调校。",
    "Use Custom Tuning Profile": "使用自定义调校配置",
    "Use custom tuning profile for advanced lateral control.": "使用自定义调校配置进行高级横向控制。",
    "In Lane Offset": "车道内偏移",
    "Positions car further left (negative) or right (positive).": "负值偏左，正值偏右，调整车辆在车道内的位置。",
    "Lane Change Factor High": "变道高曲率系数",
    "Adjust lane change curvature aggressiveness (lower = slower).": "调整变道曲率激进度（越小越柔和）。",
    "Predicted Curvature Blend Ratio High": "预测曲率融合比（弯道）",
    "Adjust the blend ratio of predicted curvature in curves.": "调整弯道中预测曲率的融合比例。",
    "Predicted Curvature Blend Ratio Low": "预测曲率融合比（直道）",
    "Adjust the blend ratio of predicted curvature in straightaways.": "调整直道中预测曲率的融合比例。",
    "Low Curvature PID Gain": "低曲率 PID 增益",
    "Adjust the gain of the PID controller for low curvature.": "调整低曲率工况的 PID 控制器增益。",
    "High Curvature PID Gain": "高曲率 PID 增益",
    "Adjust the gain of the PID controller for high curvature.": "调整高曲率工况的 PID 控制器增益。",
    "Wheel Angle Lookup Time": "方向盘角度查表时间",
    "Time window used for wheel angle lookups in lateral tuning.": "横向调校中方向盘角度查表使用的时间窗口。",
    "Path Offset Lookup Time": "路径偏移查表时间",
    "Time window used for path offset lookups in lateral tuning.": "横向调校中路径偏移查表使用的时间窗口。",
    "Enable Debug Logging": "启用调试日志",
    "Enables additional debug output.": "启用额外的调试输出。",
    "Enable BluePilot rlog Uploader": "启用 BluePilot rlog 上传",
    "Disabled in params.json. Reserved for development data collection.": "在 params.json 中已禁用，仅保留用于开发数据采集。",
    "HEV Data Available": "混动数据可用",
    "Read-only flag set when hybrid vehicle data is present.": "检测到混动车辆数据时置位的只读标志。",
    "HEV Battery Data Available": "混动电池数据可用",
    "Read-only flag set when hybrid battery data is present.": "检测到混动电池数据时置位的只读标志。",
    "Lane Line Calibration Required": "需要车道线标定",
    "Read-only flag raised when lane line calibration is needed.": "需要车道线标定时置位的只读标志。",
    "Last Seen BluePilot Version": "最近使用的 BluePilot 版本",
    "Version recorded by the BluePilot updater.": "由 BluePilot 更新器记录的版本号。",
    "All Parameters": "全部参数",
    "Inspect all parameters in /data/params/d (migrated from Qt param_list_viewer).":
        "查看 /data/params/d 中的全部参数（由 Qt 参数查看器迁移）。",
    # option labels
    "Auto Detect": "自动识别",
    "Stock": "原厂",
    "Small": "小",
    "Medium": "中",
    "Large": "大",
    "Ex-Large": "特大",
    "BP Blue": "BP 蓝",
    "BP Red": "BP 红",
    "BP Green": "BP 绿",
    "BP Orange": "BP 橙",
    "BP Purple": "BP 紫",
    "BP Yellow": "BP 黄",
    "BP Cyan": "BP 青",
    "BP White": "BP 白",
    "BP Pink": "BP 粉",
    # vehicle names
    "Ford Bronco Sport (2021-2024)": "福特烈马运动版 (2021-2024)",
    "Ford Edge (2019-2024)": "福特锐界 (2019-2024)",
    "Lincoln Nautilus (2019-2024)": "林肯航海家 (2019-2024)",
    "Ford Explorer (2020-2024)": "福特探险者 (2020-2024)",
    "Lincoln Aviator (2020-2024)": "林肯飞行家 (2020-2024)",
    "Ford Escape (2020-2022)": "福特锐际 (2020-2022)",
    "Lincoln Corsair (2020-2022)": "林肯冒险家 (2020-2022)",
    "Ford Escape (2023-2025)": "福特锐际 (2023-2025)",
    "Lincoln Corsair (2023-2025)": "林肯冒险家 (2023-2025)",
    "Ford F-150 (2021-2023)": "福特 F-150 (2021-2023)",
    "Ford F-150 Lightning (2022-2025)": "福特 F-150  Lightning 电动版 (2022-2025)",
    "Ford Expedition (2022-2024)": "福特远征 (2022-2024)",
    "Lincoln Navigator (2022-2024)": "林肯领航员 (2022-2024)",
    "Ford Mustang Mach-E (2021-2024)": "福特野马 Mach-E (2021-2024)",
    "Ford Maverick 1st Gen": "福特 Maverick 第一代",
    "Ford Ranger (2023-2024)": "福特 Ranger (2023-2024)",
    # statistics cards
    "System Resources": "系统资源",
    "Connectivity": "连接状态",
    "Storage": "存储",
    "CPU Usage": "CPU 占用",
    "Memory Usage": "内存占用",
    "CPU Temp": "CPU 温度",
    "GPU Temp": "GPU 温度",
    "Memory Temp": "内存温度",
    "NVME Temp": "固态硬盘温度",
    "Modem Temp": "调制解调器温度",
    "PMIC Temp": "电源管理芯片温度",
    "Max Temp": "最高温度",
    "Fan Speed": "风扇转速",
    "Power Draw": "功耗",
    "Uptime": "开机时长",
    "Network Type": "网络类型",
    "Signal Strength": "信号强度",
    "Network": "网络",
    "State": "状态",
    "Cellular RX": "蜂窝下行",
    "Cellular TX": "蜂窝上行",
    "Metered": "按流量计费",
    "RX Data": "接收流量",
    "TX Data": "发送流量",
    "IP Address": "IP 地址",
    "No IP": "无 IP",
    "Data Free Space": "数据区可用空间",
    "Data Total Size": "数据区总容量",
    "Data Used": "数据区已用",
    "System Free Space": "系统区可用空间",
    "System Total Size": "系统区总容量",
    "System Used": "系统区已用",
    "Route Data": "行程记录数据",
    "No storage devices found": "未找到存储设备",
    "cores": "核",
    # utilities
    "Model Data Viewer": "模型数据查看器",
    "Live modelV2 diagnostics (2 Hz)": "实时 modelV2 诊断数据（2 Hz）",
    "Browse every parameter in /data/params/d": "浏览 /data/params/d 中的全部参数",
    "Recent Crashes": "最近崩溃记录",
    "View /data/community/crashes/error.txt": "查看 /data/community/crashes/error.txt",
    "BluePilot Log": "BluePilot 日志",
    "View /data/logs/bp_logger/bluepilot.log": "查看 /data/logs/bp_logger/bluepilot.log",
    "BluePilot Changelog": "BluePilot 更新日志",
    "View CHANGELOGS_BP.md": "查看 CHANGELOGS_BP.md",
    "Recent Changes": "最近变更",
    "View recent changes for the current version": "查看当前版本的最近变更",
    "No recent changes available.": "暂无最近变更记录。",
    "Are you sure you want to execute this command?": "确定要执行此命令吗？",
    "Model Data": "模型数据",
    "Parameter List": "参数列表",
    "Loading...": "加载中...",
    "Command finished": "命令已结束",
    "Running command...": "正在执行命令...",
    "No file content": "文件内容为空",
    # trip statistics
    "Current Trip": "本次行程",
    "Total Statistics": "累计统计",
    "Trip Duration": "行驶时长",
    "Trip Distance": "行驶里程",
    "Average Speed": "平均车速",
    "Max Speed": "最高车速",
    "Engaged Distance": "辅助驾驶里程",
    "Engaged Ratio": "辅助驾驶占比",
    "Fuel Level": "油量 / 电量",
    "Total Distance": "累计里程",
    "Total Drive Time": "累计驾驶时长",
    "Total Engaged Distance": "累计辅助驾驶里程",
    "Total Engaged Time": "累计辅助驾驶时长",
    "Reset Current Trip": "重置本次行程",
    "Reset this trip? Total statistics will be kept.": "确定重置本次行程吗？累计统计会保留。",
    "Sampling vehicle speed...": "正在采样车速...",
    "Waiting for vehicle data": "等待车辆数据",
    "km": "公里",
    "min": "分钟",
    "h": "小时",
    "m": "分",
    "s": "秒",
    "Started": "开始",
    "Stopped": "停止",
    # toggles
    "Model Path Color": "模型路径颜色",
    "Choose the BluePilot model path color": "选择 BluePilot 模型路径颜色",
    # toggles / common HUD & toggles labels
    "Enable openpilot": "启用 openpilot",
    "Experimental Mode": "实验模式",
    "Disengage on Accelerator Pedal": "踩油门时退出",
    "Driving Personality": "驾驶风格",
    "Aggressive": "激进",
    "Standard": "标准",
    "Relaxed": "柔和",
    "Enable Lane Departure Warnings": "启用车道偏离预警",
    "Always-On Driver Monitoring": "始终开启驾驶员监测",
    "Record and Upload Driver Camera": "录制并上传驾驶员摄像头",
    "Record Microphone Audio": "录制麦克风音频",
    "Use Metric System": "使用公制单位",
    "Get Network Info": "获取网络信息",
    "Get Info": "获取信息",
    "View Launch Log": "查看启动日志",
    "Test Command": "测试命令",
    "Install Comma Utility": "安装 Comma 工具",
    "Install": "安装",
    "Test Force Update (Dry Run)": "测试强制更新（模拟）",
    "Test Update": "测试更新",
    "Force Update to bp-5.0-beta": "强制更新到 bp-5.0-beta",
    "Force Update": "强制更新",
    "Command is Running...": "命令正在执行...",
    "Stopped by user.": "用户已停止。",
    "Command timed out.": "命令超时。",
    "Command stopped by user.": "用户已停止命令。",
    "Skipped: only available on comma devices.": "已跳过：仅支持 comma 设备。",
    "MAX": "限速",
    "MAP": "地图",
    "TEST": "测试",
    "(empty file)": "（空文件）",
    "(empty)": "（空）",
    "No parameters available.": "无可用参数。",
    "Read-only view of /data/params/d": "/data/params/d 只读视图",
    "Waiting for modelV2...": "正在等待 modelV2...",
    "modelV2 is not available (car must be powered on).": "modelV2 不可用（车辆需上电）。",
    # --- BluePilot raylib UI completion (settings panels, dialogs, alerts) ---
    'Lat. Tuning': '横向调校',
    'Debug': '调试',
    'Info': '信息',
    'System Preferences:': '系统偏好设置：',
    'Visual Onroad Preferences:': '行车视觉偏好设置：',
    'Cluster Preferences:': '仪表盘偏好设置：',
    'Lateral Controls:': '横向控制：',
    'Additional Lateral Tuning:': '附加横向调校：',
    'Utility Commands:': '实用命令：',
    'Parameter Viewer': '参数查看器',
    'Debug Preferences:': '调试偏好设置：',
    'System Status': '系统状态',
    'Info:': '信息：',
    'Quiet Mode - Warnings/Alerts Only': '静音模式 - 仅警告/提示音',
    'BluePilot displays alerts but only plays important warning sounds.': 'BluePilot 仅显示提示并播放重要警告音。',
    'Force the fingerprint for the selected vehicle so it exits Dashcam Mode and can drive.': '强制使用所选车型指纹，使其退出行车记录仪模式并可以驾驶。',
    'Customize the color of the driving path overlay': '自定义行驶路径叠加层的颜色',
    'Adjusts the size of the radar lead vehicle overlay': '调整雷达前车叠加层的尺寸',
    'Adjusts the size of the hybrid drive gauge': '调整混动驱动仪表的尺寸',
    'Enables hands-free UI for supported vehicles.': '为支持的车型启用免手持界面。',
    'Send Openpilot lane departure signals for native cluster alerts.': '发送 Openpilot 车道偏离信号以触发原厂仪表提示。',
    'Adjusts lane position - left (-) / right (+)': '调整车道内位置：左 (-) / 右 (+)',
    'Enable Auto Lanefull Mode similar to legacy SunnyPilot': '启用类似旧版 SunnyPilot 的自动完整车道模式',
    'Enable Lane Full Mode': '启用完整车道模式',
    'Adjust the gain of the PID controller for low curvature': '调整低曲率工况的 PID 控制器增益',
    'Use custom tuning profile for advanced lateral control': '使用自定义调校配置进行高级横向控制',
    'Enable this to collect more detailed logs for the route.': '启用后可收集更详细的行程日志。',
    'View all available parameters in the system': '查看系统中所有可用参数',
    'Displays live parameters': '显示实时参数',
    'Live Parameters': '实时参数',
    'Read-only view of liveParameters': 'liveParameters 只读视图',
    'No live parameters available yet.': '暂无实时参数。',
    'Failed to read live parameters: {err}': '读取实时参数失败：{err}',
    'Failed to load changes data: {err}': '加载变更数据失败：{err}',
    'View the latest changes and updates for BluePilot': '查看 BluePilot 的最新变更与更新',
    'View recent changes and updates for the current version': '查看当前版本的最近变更与更新',
    'View the crashes file': '查看崩溃记录文件',
    'View the BluePilot log': '查看 BluePilot 日志',
    'Get network info using ifconfig': '使用 ifconfig 获取网络信息',
    'Joystick Control': '摇杆控制',
    'Start Joystick': '启动摇杆',
    'Are you sure you want to start Joystick Control?': '确定要启动摇杆控制吗？',
    'View the launch log': '查看启动日志',
    'GSM Metered Mode Enabled': '启用 GSM 计费网络模式',
    'Toggle GSM metered mode': '切换 GSM 计费网络模式',
    'Disable Updates': '禁用更新',
    'Toggle Disable Updates': '切换禁用更新',
    'Simulate force update without changes': '模拟强制更新（不做更改）',
    'Force update by cloning fresh bp-5.0-beta branch. Replaces /data/openpilot with automatic rollback on failure. Reboot required after completion.': '通过克隆全新 bp-5.0-beta 分支强制更新。将替换 /data/openpilot，失败时自动回滚。完成后需重启。',
    'This will force update to bp-5.0-beta by cloning a fresh copy. Your device will need to reboot after the update completes. Continue?': '这将通过克隆全新副本强制更新到 bp-5.0-beta。更新完成后设备需要重启。是否继续？',
    'Yes, Force Update': '是，强制更新',
    'Start': '开始',
    'Rainbow': '彩虹',
    'Blue': '蓝色',
    'Green': '绿色',
    'Purple': '紫色',
    'Orange': '橙色',
    'Red': '红色',
    'Cyan': '青色',
    'Yellow': '黄色',
    'Command finished with code {code}.': '命令已结束，返回码 {code}。',
    'Unable to read file:': '无法读取文件：',
    'Failed to start command:': '启动命令失败：',
    'Params unavailable:': '参数不可用：',
    'Enable ADB': '启用 ADB',
    'ADB (Android Debug Bridge) allows connecting to your device over USB or over the network. See https://docs.comma.ai/how-to/connect-to-comma for more info.': 'ADB（Android 调试桥）允许通过 USB 或网络连接设备。详情请见 https://docs.comma.ai/how-to/connect-to-comma 。',
    'SSH Key': 'SSH 密钥',
    'Warning: This grants SSH access to all public keys in your GitHub settings. Never enter a GitHub username other than your own. A comma employee will NEVER ask you to add their GitHub username.': '警告：这会授予你 GitHub 设置中所有公钥的 SSH 访问权限。切勿输入非本人的 GitHub 用户名。comma 员工绝不会要求你添加其 GitHub 用户名。',
    'Joystick Debug Mode': '摇杆调试模式',
    'Preview the driver facing camera to ensure that driver monitoring has good visibility. (vehicle must be off)': '预览驾驶员摄像头画面，确保驾驶员监测视野良好。（车辆必须处于熄火状态）',
    'Longitudinal Maneuver Mode': '纵向机动模式',
    'openpilot Longitudinal Control (Alpha)': 'openpilot 纵向控制（Alpha）',
    'WARNING: openpilot longitudinal control is in alpha for this car and may disable Automatic Emergency Braking (AEB). Enabling Experimental mode is recommended. Changing this setting will restart openpilot if the car is powered on.': '警告：openpilot 纵向控制在此车型上处于 Alpha 阶段，可能禁用自动紧急制动（AEB）。建议同时开启实验模式。车辆上电时更改此设置会重启 openpilot。',
    'Enable': '启用',
    'Enter your GitHub username': '输入你的 GitHub 用户名',
    'Request timed out': '请求超时',
    "No SSH keys found for user '{username}'": '未找到用户“{username}”的 SSH 密钥',
    'ADD': '添加',
    'REMOVE': '移除',
    'LOADING': '加载中',
    'Dongle ID': '设备 ID',
    'Serial': '序列号',
    'Pair Device': '配对设备',
    'PAIR': '配对',
    'Driver Camera': '驾驶员摄像头',
    'PREVIEW': '预览',
    'Reset Calibration': '重置标定',
    'RESET': '重置',
    'openpilot requires the device to be mounted within 4° left or right and within 5° up or 9° down. openpilot is continuously calibrating, resetting is rarely required.': 'openpilot 要求设备安装角度左右不超过 4°、上不超过 5°、下不超过 9°。openpilot 会持续自动标定，通常无需重置。',
    'Regulatory': '法规信息',
    'Review Training Guide': '查看培训指南',
    'REVIEW': '查看',
    'Review the rules, features, and limitations of openpilot': '查看 openpilot 的规则、功能与限制',
    'Change Language': '更改语言',
    'CHANGE': '更改',
    'Reboot': '重启',
    'Power Off': '关机',
    'Select a language': '选择语言',
    'Disengage to Reset Calibration': '请先退出辅助驾驶再重置标定',
    'Are you sure you want to reset calibration?': '确定要重置标定吗？',
    'Disengage to Reboot': '请先退出辅助驾驶再重启',
    'Are you sure you want to reboot?': '确定要重启吗？',
    'Disengage to Power Off': '请先退出辅助驾驶再关机',
    'Are you sure you want to power off?': '确定要关机吗？',
    'Training guide not available.': '培训指南不可用。',
    'Pair your device with comma connect (connect.comma.ai) and claim your comma prime offer.': '将设备与 comma connect（connect.comma.ai）配对并领取 comma prime 优惠。',
    'Finish Setup': '完成设置',
    'Pair device': '配对设备',
    'Open': '打开',
    'Pair your device to your comma account': '将设备配对到你的 comma 账户',
    'Go to https://connect.comma.ai on your phone': '在手机上访问 https://connect.comma.ai',
    'Click "add new device" and scan the QR code on the right': '点击“添加新设备”并扫描右侧二维码',
    'Bookmark connect.comma.ai to your home screen to use it like an app': '将 connect.comma.ai 添加到主屏幕，像应用一样使用',
    'Current Version': '当前版本',
    'Download': '下载',
    'CHECK': '检查',
    'DOWNLOAD': '下载',
    'Install Update': '安装更新',
    'INSTALL': '安装',
    'Target Branch': '目标分支',
    'SELECT': '选择',
    'Uninstall': '卸载',
    'UNINSTALL': '卸载',
    'Select the branch to update to': '选择要更新到的分支',
    'Select a branch': '选择分支',
    'Updates are only downloaded while the car is off.': '仅在车辆熄火时下载更新。',
    'checking...': '检查中...',
    'downloading...': '下载中...',
    'finalizing update...': '正在完成更新...',
    'never': '从未',
    'now': '刚刚',
    '{} minute ago': '{} 分钟前',
    '{} minutes ago': '{} 分钟前',
    '{} hour ago': '{} 小时前',
    '{} hours ago': '{} 小时前',
    '{} day ago': '{} 天前',
    '{} days ago': '{} 天前',
    'failed to check for update': '检查更新失败',
    'update available': '有可用更新',
    'up to date, last checked {}': '已是最新，上次检查：{}',
    'up to date, last checked never': '已是最新，尚未检查过',
    'Install this update and reboot?': '安装此更新并重启？',
    'Are you sure you want to uninstall?': '确定要卸载吗？',
    'Firehose Mode': 'Firehose 模式',
    "openpilot learns to drive by watching humans, like you, drive.\n\nFirehose Mode allows you to maximize your training data uploads to improve openpilot's driving models. More data means bigger models, which means better Experimental Mode.": 'openpilot 通过观察像你一样的驾驶员来学习驾驶。\n\nFirehose 模式可最大化训练数据上传量，从而改进 openpilot 的驾驶模型。数据越多，模型越强，实验模式表现越好。',
    "For maximum effectiveness, bring your device inside and connect to a good USB-C adapter and Wi-Fi weekly.\n\nFirehose Mode can also work while you're driving if connected to a hotspot or unlimited SIM card.\n\nFrequently Asked Questions\n\nDoes it matter how or where I drive? Nope, just drive as you normally would.\n\nDo all of my segments get pulled in Firehose Mode? No, we selectively pull a subset of your segments.\n\nWhat's a good USB-C adapter? Any fast phone or laptop charger should be fine.\n\nDoes it matter which software I run? Yes, only upstream openpilot (and particular forks) are able to be used for training.": '为达到最佳效果，请每周将设备带回室内，连接良好的 USB-C 电源适配器和 Wi-Fi。\n\n如果连接热点或不限流量 SIM 卡，Firehose 模式在行驶时也可工作。\n\n常见问题\n\n驾驶方式或地点有影响吗？没有，正常驾驶即可。\n\n我的所有路段都会被 Firehose 模式拉取吗？不会，我们会选择性拉取一部分路段。\n\n什么样的 USB-C 适配器合适？任何快速手机或笔记本充电器都可以。\n\n我使用什么软件有影响吗？有，只有上游 openpilot（及特定分支）可用于训练。',
    '{} segment(s) of your driving is in the training dataset so far.': '目前已有 {} 段驾驶数据进入训练集。',
    'ACTIVE': '已激活',
    'INACTIVE: connect to an unmetered network': '未激活：请连接非计费网络',
    "Maximize your training data uploads to improve openpilot's driving models.": '最大化训练数据上传，改进 openpilot 的驾驶模型。',
    'Use the openpilot system for adaptive cruise control and lane keep driver assistance. Your attention is required at all times to use this feature.': '使用 openpilot 系统实现自适应巡航和车道保持辅助。使用此功能时请始终保持注意力集中。',
    'When enabled, pressing the accelerator pedal will disengage openpilot.': '启用后，踩下加速踏板将退出 openpilot。',
    'Standard is recommended. In aggressive mode, openpilot will follow lead cars closer and be more aggressive with the gas and brake. In relaxed mode openpilot will stay further away from lead cars. On supported cars, you can cycle through these personalities with your steering wheel distance button.': '推荐使用标准模式。激进模式下，openpilot 会更靠近前车，油门和刹车更积极；柔和模式下，openpilot 会与前车保持更远距离。在支持的车型上，可通过方向盘车距按钮切换驾驶风格。',
    'Receive alerts to steer back into the lane when your vehicle drifts over a detected lane line without a turn signal activated while driving over 31 mph (50 km/h).': '当车辆在未打转向灯且车速超过 31 mph（50 km/h）时压过检测到的车道线，会发出提示以转回车道。',
    'Enable driver monitoring even when openpilot is not engaged.': '即使 openpilot 未启用，也开启驾驶员监测。',
    'Upload data from the driver facing camera and help improve the driver monitoring algorithm.': '上传驾驶员摄像头数据，帮助改进驾驶员监测算法。',
    'Display speed in km/h instead of mph.': '以 km/h 而非 mph 显示车速。',
    'Record and store microphone audio while driving. The audio will be included in the dashcam video in comma connect.': '行驶时录制并保存麦克风音频，该音频会包含在 comma connect 的行车记录视频中。',
    'Disengage on Accelerator Pedal': '踩油门时退出',
    'Offline': '离线',
    'Ethernet': '以太网',
    'Unknown': '未知',
    'TEMP': '温度',
    'CAUTION': '注意',
    'GOOD': '正常',
    'HIGH': '过热',
    'CONNECT': '连接',
    'ONLINE': '在线',
    'OFFLINE': '离线',
    'ERROR': '异常',
    'VEHICLE': '车辆',
    'NO': '无',
    'PANDA': 'Panda',
    'UPDATE': '更新',
    '{} ALERT': '{} 条警告',
    '{} ALERTS': '{} 条警告',
    'Scanning Wi-Fi networks...': '正在扫描 Wi-Fi 网络...',
    'Enter password': '输入密码',
    'for': '连接',
    'Forget Wi-Fi Network "{ssid}"?': '忘记 Wi-Fi 网络“{ssid}”？',
    'Forget': '忘记',
    'CONNECTING...': '正在连接...',
    'FORGETTING...': '正在忘记...',
    'Keyboard Input': '键盘输入',
    'Type your text below': '在下方输入文本',
    'You typed:': '你输入了：',
    'Canceled': '已取消',
    'EXPERIMENTAL MODE ON': '实验模式已开启',
    'CHILL MODE ON': '舒适模式已开启',
    'Snooze Update': '稍后更新',
    'Reboot and Update': '重启并更新',
    'No release notes available.': '暂无更新说明。',
    # Toggles restored from Qt UI
    'Dynamic Experimental Control': '动态实验控制',
    'Enable Dynamic Experimental Control': '启用动态实验控制',
    'Enable toggle to allow the model to determine when to use sunnypilot ACC or sunnypilot End to End Longitudinal.':
        '启用后由模型决定何时使用 sunnypilot ACC 或端到端纵向控制。',
    'Acceleration Personality': '加速模式',
    'Normal is recommended. In sport mode, sunnypilot will provide aggressive acceleration for a dynamic driving experience. In eco mode, sunnypilot will apply smoother and more relaxed acceleration. On supported cars, you can cycle through these acceleration personality within Onroad Settings on the driving screen.':
        '推荐使用标准模式。运动模式下，sunnypilot 会提供更激进的加速体验；经济模式下，加速会更平顺柔和。支持的车型可在行车界面的设置中切换加速模式。',
    'Sport': '运动',
    'Normal': '标准',
    'Eco': '经济',
    'Vibe Personality Controller': 'Vibe 驾驶风格控制器',
    'Vibe Acceleration Personality': 'Vibe 加速风格',
    'Advanced driving personality system with separate controls for acceleration behavior (Eco/Normal/Sport) and following distance/braking (Relaxed/Standard/Aggressive). Customize your driving experience with independent acceleration and distance personalities.':
        '高级驾驶风格系统：分别控制加速行为（经济/标准/运动）和跟车距离/制动（舒适/标准/积极），可独立定制加速与跟车风格。',
    'Controls acceleration behavior: Eco (efficient), Normal (balanced), Sport (responsive). Adjust how aggressively the vehicle accelerates while maintaining smooth operation.':
        '控制加速行为：经济（高效）、标准（均衡）、运动（灵敏）。在保持平顺的同时调整车辆加速的激进程度。',
    'Following Distance Personality': '跟车距离风格',
    'Controls following distance and braking behavior: Relaxed (longer distance, gentler braking), Standard (balanced), Aggressive (shorter distance, firmer braking). Fine-tune your comfort level in traffic situations.':
        '控制跟车距离和制动行为：舒适（距离更长、制动更柔和）、标准（均衡）、积极（距离更短、制动更果断）。在拥堵路况下微调舒适度。',
    # Device panel restored from Qt UI
    'Always Offroad': '永远离路模式',
    'Keeps the device offroad after boot and prevents engaging until disabled.': '设备将保持离路状态且无法激活，直到关闭此选项。',
    'Are you sure you want to enter Always Offroad mode?': '确定要进入永远离路模式吗？',
    'Are you sure you want to exit Always Offroad mode?': '确定要退出永远离路模式吗？',
    'Disengage to Enter Always Offroad Mode': '请先退出自动驾驶以进入永远离路模式',
    'Wake-Up Behavior': '唤醒行为',
    'Controls state of the device after boot/sleep.': '控制设备启动/休眠后的状态。',
    'Default': '默认',
    'Offroad': '离路',
    'Max Time Offroad': '最长离路时间',
    'Device will automatically shutdown after set time once the engine is turned off.<br/>(30h is the default)':
        '发动机关闭后，设备将在设定时间后自动关机。<br/>（默认 30 小时）',
    'Always On': '始终开启',
    'Quiet Mode': '静音模式',
    'Warnings and alerts only, mute other sounds.': '仅保留警告和提醒，静音其他提示音。',
    '2h': '2 小时',
    '3h': '3 小时',
    '5h': '5 小时',
    '10h': '10 小时',
    '24h': '24 小时',
    '30h (default)': '30 小时（默认）',
    'Show Advanced Controls': '显示高级控制项',
    'Toggle visibility of advanced sunnypilot controls.': '切换高级 sunnypilot 控制项的可见性。',
    'Enable GitHub runner service': '启用 GitHub Runner 服务',
    'Enables or disables the github runner service.': '启用或禁用 GitHub Runner 服务。',
    'Enable Quickboot Mode': '启用快速启动模式',
    'Error Log': '错误日志',
    'View the error log for sunnypilot crashes.': '查看 sunnypilot 崩溃的错误日志。',
    # Home trip statistics card
    'Trip': '行程',
    'Total': '累计',
    'Distance': '距离',
    'Duration': '时长',
    'Engaged': '已参与',
    'This trip': '本次行程',
    'Upgrade Now': '现在升级',
    'Become a comma prime member at connect.comma.ai': '打开 connect.comma.ai 以注册 comma prime 会员',
    'PRIME FEATURES:': 'comma prime 特权：',
    'Remote access': '远程访问',
    '24/7 LTE connectivity': '全天候 LTE 连接',
    '1 year of drive storage': '一年的行驶记录存储空间',
    'Remote snapshots': '远程快照',
    'SUBSCRIBED': '已订阅',
    # settings sidebar (sunnypilot panels)
    'Steering': '转向',
    'Cruise': '巡航',
    'Visuals': '视觉',
    'Models': '模型',
    'Map': '地图',
    'Trips': '行程',
    'sunnylink': 'sunnylink',
    # Map / OSM panel
    'Mapd Version': '地图数据版本',
    'Loading...': '加载中...',
    'Downloaded Maps': '已下载地图',
    'DELETE': '删除',
    'Deleting...': '正在删除...',
    'Offline Maps ETA': '离线地图剩余时间',
    'Time Elapsed': '已用时间',
    'Database Update': '数据库更新',
    'CHECK': '检查',
    'UPDATE': '更新',
    'REFRESH': '刷新',
    'Country': '国家/地区',
    'SELECT': '选择',
    'State': '州/省',
    'Download starting...': '开始下载...',
    'Error: Invalid download. Retry.': '错误：无效下载，请重试。',
    'Download complete!': '下载完成！',
    'Downloaded': '已下载',
    'Ready': '就绪',
    'Calculating...': '计算中...',
    'Calculating ETA...': '正在计算剩余时间...',
    'Time remaining: ': '剩余时间：',
    'Fetching Country list...': '正在获取国家/地区列表...',
    'Fetching State list...': '正在获取州/省列表...',
    'Search Country': '搜索国家/地区',
    'Search State': '搜索州/省',
    'Enter search keywords, or leave blank to list all countries.': '输入搜索关键词，留空则列出所有国家/地区。',
    'Enter search keywords, or leave blank to list all states.': '输入搜索关键词，留空则列出所有州/省。',
    'Select Country': '选择国家/地区',
    'Select State': '选择州/省',
    'No results found for keywords: %1': '未找到匹配关键词的结果：%1',
    'All States (~4.8 GB)': '全部州/省（约 4.8 GB）',
    'All': '全部',
    '== None ==': '== 无 ==',
    'This will delete ALL downloaded maps\n\nAre you sure you want to delete all the maps?':
        '这将删除所有已下载的地图\n\n确定要删除全部地图吗？',
    'Yes, delete all the maps.': '是，删除全部地图。',
    'This will start the download process and it might take a while to complete.':
        '这将开始下载过程，可能需要一段时间才能完成。',
    'Warning: You are on a metered connection!': '警告：当前为按流量计费的网络！',
    'Continue on Metered': '继续（按流量计费）',
    'Start Download': '开始下载',
    'Failed to fetch location list. Check your network connection.': '获取位置列表失败，请检查网络连接。',
    # Steering (Lateral) panel
    'Modular Assistive Driving System (MADS)': '模块化辅助驾驶系统（MADS）',
    'Enable the beloved MADS feature. Disable toggle to revert back to stock sunnypilot engagement/disengagement.':
        '启用 MADS 功能。关闭后将恢复为原版 sunnypilot 的激活/退出方式。',
    'Customize MADS': '自定义 MADS',
    'Customize Lane Change': '自定义变道',
    'Pause Lateral Control with Blinker': '打转向灯时暂停横向控制',
    'Pause lateral control with blinker when traveling below the desired speed selected.':
        '当车速低于所选速度时，打转向灯将暂停横向控制。',
    'Pause Lateral Control Speed': '暂停横向控制速度',
    'Neural Network Lateral Control (NNLC)': '神经网络横向控制（NNLC）',
    'Formerly known as "NNFF", this replaces the lateral "torque" controller, with one using a neural network trained on each car\'s (actually, each separate EPS firmware) driving data for increased controls accuracy.':
        '原称 NNFF，用神经网络替代横向扭矩控制器，基于各车型（实际为各 EPS 固件）驾驶数据训练，提高控制精度。',
    'Toggle with Main Cruise': '随主巡航开关联动',
    'Note: For vehicles without LFA/LKAS button, disabling this will prevent lateral control engagement.':
        '注意：对于没有 LFA/LKAS 按键的车辆，关闭此项将无法激活横向控制。',
    'Unified Engagement Mode (UEM)': '统一激活模式（UEM）',
    'Engage lateral and longitudinal control with cruise control engagement. Note: Once lateral control is engaged via UEM, it will remain engaged until it is manually disabled via the MADS button or car shut off.':
        '通过巡航控制同时激活横向和纵向控制。注意：通过 UEM 激活横向控制后，将保持激活，直到手动通过 MADS 按键关闭或车辆熄火。',
    'Steering Mode on Brake Pedal': '踩刹车时的转向模式',
    'Choose how Automatic Lane Centering (ALC) behaves after the brake pedal is manually pressed in sunnypilot. Remain Active: ALC will remain active when the brake pedal is pressed. Pause: ALC will pause when the brake pedal is pressed. Disengage: ALC will disengage when the brake pedal is pressed.':
        '选择在 sunnypilot 中手动踩下刹车后自动车道居中（ALC）的行为。保持激活：踩刹车时 ALC 保持激活。暂停：踩刹车时 ALC 暂停。退出：踩刹车时 ALC 退出。',
    'Remain Active': '保持激活',
    'Pause': '暂停',
    'Disengage': '退出',
    'Auto Lane Change by Blinker': '打转向灯自动变道',
    'Set a timer to delay the auto lane change operation when the blinker is used. No nudge on the steering wheel is required to auto lane change if a timer is set. Default is Nudge. Please use caution when using this feature. Only use the blinker when traffic and road conditions permit.':
        '设置打转向灯后延迟自动变道的时间。设置计时器后无需轻推方向盘即可自动变道，默认是轻推。请谨慎使用，仅在交通和道路条件允许时使用转向灯。',
    'Auto Lane Change: Delay with Blind Spot': '自动变道：盲区延迟',
    'Toggle to enable a delay timer for seamless lane changes when blind spot monitoring (BSM) detects a obstructing vehicle, ensuring safe maneuvering.':
        '启用后，当盲区监测（BSM）检测到有车时，将延迟变道以确保安全。',
    'Off': '关闭',
    'Nudge': '轻推',
    'Nudgeless': '无需轻推',
    '0.5 s': '0.5 秒',
    '1 s': '1 秒',
    '2 s': '2 秒',
    '3 s': '3 秒',
    'Are you sure you want to enable %1?': '确定要启用 %1 吗？',
    'Are you sure you want to disable %1?': '确定要禁用 %1 吗？',
    # Cruise (Longitudinal) panel
    'Dynamic Experimental Control (DEC)': '动态实验控制（DEC）',
    'Enable toggle to allow the model to determine when to use sunnypilot ACC or sunnypilot End to End Longitudinal.':
        '允许模型决定何时使用 sunnypilot ACC 或端到端纵向控制。',
    'Custom ACC Speed Increments': '自定义 ACC 速度增量',
    'Enable custom Short & Long press increments for cruise speed increase/decrease.':
        '启用自定义巡航速度增减的短按/长按步进值。',
    'Short Press': '短按',
    'Long Press': '长按',
    '(Default)': '（默认）',
    # Visuals panel
    'Show Blind Spot Warnings': '显示盲区警告',
    'Enabling this will display warnings when a vehicle is detected in your blind spot as long as your car has BSM supported.':
        '启用后，当车辆配备盲区监测（BSM）并检测到盲区有车时将显示警告。',
    'Display Metrics Below Chevron': '在箭头下方显示指标',
    'Display useful metrics below the chevron that tracks the lead car (only applicable to cars with openpilot longitudinal control).':
        '在跟踪前车的箭头下方显示实用指标（仅适用于支持 openpilot 纵向控制的车辆）。',
    'Distance': '距离',
    'Speed': '速度',
    'Time': '时间',
    # Vehicle panel
    'SEARCH': '搜索',
    'SEARCHING': '搜索中',
    'REMOVE': '移除',
    'Search your vehicle': '搜索你的车辆',
    'Enter model year (e.g., 2021) and model name (Toyota Corolla):': '输入年款（例如 2021）和车型名称（如 Toyota Corolla）：',
    'Select a vehicle': '选择车辆',
    'No vehicles found for query: %1': '未找到匹配的车辆：%1',
    'Vehicle Selector': '车辆选择器',
    'This setting will take effect immediately.': '此设置将立即生效。',
    'This setting will take effect once the device enters offroad state.': '此设置将在设备进入停车状态后生效。',
    'Unrecognized Vehicle': '未识别车辆',
    'Select vehicle to force fingerprint manually. Colors represent fingerprint status: green = fingerprinted automatically, blue = manually selected, yellow = not fingerprinted.':
        '选择车辆以手动强制指纹识别。颜色表示指纹状态：绿色 = 自动识别，蓝色 = 手动选择，黄色 = 未识别。',
    # Models panel
    'Current Model': '当前模型',
    'SELECT': '选择',
    'Select a Model': '选择模型',
    'No models available yet. Tap Refresh Model List to fetch the latest list.': '暂无可用模型，请先点击“刷新模型列表”获取最新列表。',
    'Model download has started in the background.': '模型已在后台开始下载。',
    'Refresh Model List': '刷新模型列表',
    'CLEAR': '清除',
    'Clear Model Cache': '清除模型缓存',
    'Fetching Latest Models': '正在获取最新模型',
    'Live Learning Steer Delay': '实时学习转向延迟',
    'Enable this for the car to learn and adapt its steering response time. Disable to use a fixed steering response time. Keeping this on provides the stock openpilot experience. The Current value is updated automatically when the vehicle is Onroad.':
        '启用后车辆会学习并适应转向响应时间；关闭则使用固定转向响应时间。保持开启可获得原版 openpilot 体验。当前值会在行车时自动更新。',
    'Adjust Software Delay': '调整软件延迟',
    'Adjust the software delay when Live Learning Steer Delay is toggled off. The default software delay value is 0.2':
        '关闭实时学习转向延迟时调整软件延迟，默认值为 0.2 秒。',
    'This will delete ALL downloaded models from the cache except the currently active model. Are you sure you want to continue?':
        '这将删除缓存中所有已下载模型（当前激活模型除外），确定要继续吗？',
    'Clear Cache': '清除缓存',
    # sunnylink panel
    'For secure backup, restore, and remote configuration': '用于安全备份、恢复和远程配置',
    'Enable sunnylink': '启用 sunnylink',
    'This is the master switch, it will allow you to cutoff any sunnylink requests should you want to do that.':
        '这是总开关，可用于切断所有 sunnylink 请求。',
    'Device ID': '设备 ID',
    'Sponsor Status': '赞助状态',
    'SPONSOR': '赞助',
    'Become a sponsor of sunnypilot to get early access to sunnylink features when they become available.':
        '成为 sunnypilot 赞助者，抢先体验 sunnylink 新功能。',
    'Not Sponsor': '非赞助者',
    'Pair GitHub Account': '配对 GitHub 账号',
    'PAIR': '配对',
    'Pair your GitHub account to grant your device sponsor benefits, including API access on sunnylink.':
        '配对 GitHub 账号以授予设备赞助者权益，包括 sunnylink API 访问权限。',
    'Not Paired': '未配对',
    'Enable sunnylink uploader (infrastructure test)': '启用 sunnylink 上传器（基础设施测试）',
    'Enable sunnylink uploader to allow sunnypilot to upload your driving data to sunnypilot servers. (only for highest tiers, and does NOT bring ANY benefit to you. We are just testing data volume.)':
        '允许 sunnypilot 将驾驶数据上传到 sunnypilot 服务器（仅限最高等级，对您没有任何好处，仅用于测试数据量）。',
    'Backup Settings': '备份设置',
    'BACK UP': '备份',
    'Restore Settings': '恢复设置',
    'RESTORE': '恢复',
    'Back up your sunnypilot settings to sunnylink.': '将 sunnypilot 设置备份到 sunnylink。',
    'Restore the last backed up sunnypilot settings from sunnylink.': '从 sunnylink 恢复上次备份的 sunnypilot 设置。',
    'Are you sure you want to backup sunnypilot settings?': '确定要备份 sunnypilot 设置吗？',
    'Are you sure you want to restore the last backed up sunnypilot settings?': '确定要恢复上次备份的 sunnypilot 设置吗？',
    'Settings backup requested.': '已请求备份设置。',
    'Settings restore requested.': '已请求恢复设置。',
    'sunnylink Dongle ID not found. This may be due to weak internet connection or sunnylink registration issue. Please reboot and try again.':
        '未找到 sunnylink Dongle ID。可能是网络较弱或 sunnylink 注册问题，请重启后重试。',
    "Sponsorship isn't required for basic backup/restore. Click the sponsor button for more details.":
        '基础备份/恢复不需要赞助，点击赞助按钮了解更多。',
    # Device panel additions
    'Interactivity Timeout': '交互超时',
    'Apply a custom timeout for settings UI. This is the time after which settings UI closes automatically if user is not interacting with the screen.':
        '为设置界面应用自定义超时。若用户未操作屏幕，设置界面将在该时间后自动关闭。',
    'Default': '默认',
    '5 s': '5 秒',
    '10 s': '10 秒',
    '30 s': '30 秒',
    '60 s': '60 秒',
    '2 min': '2 分钟',
    '5 min': '5 分钟',
    'Reset Settings': '重置设置',
    'RESET': '重置',
    'Reset all sunnypilot settings to default. Once the settings are reset, there is no going back.':
        '将所有 sunnypilot 设置重置为默认值，重置后无法恢复。',
    'Are you sure you want to reset all sunnypilot settings to default? Once the settings are reset, there is no going back.':
        '确定要将所有 sunnypilot 设置重置为默认值吗？重置后无法恢复。',
    'The reset cannot be undone. You have been warned.': '此重置无法撤销，请谨慎操作。',
    # Trips panel
    'ALL TIME': '全部时间',
    'PAST WEEK': '最近一周',
    'Drives': '行程数',
    'Hours': '小时数',
    # Blind Spot / Lane Change panel + functional gating notes
    'Blind Spot': '盲区/变道',
    'Normal is recommended. In sport mode, sunnypilot will provide aggressive acceleration for a dynamic driving experience. In eco mode, sunnypilot will apply smoother and more relaxed acceleration. On supported cars, you can cycle through these acceleration personality within Onroad Settings on the driving screen.\n\nRequires Vibe Personality Controller and Vibe Acceleration Personality to be enabled; otherwise this setting has no effect.':
        '推荐使用标准模式。运动模式下加速更激进；经济模式下加速更平顺。支持的车型可在行车界面设置中切换。\n\n需同时开启“Vibe 驾驶风格控制器”和“Vibe 加速风格”才会生效，否则此选项不会改变车辆行为。',
    'Master switch for the Vibe personality system. When off, the Vibe Acceleration and Following Distance toggles do nothing and stock longitudinal behavior is used.\n\nWhen on, acceleration behavior (Eco/Normal/Sport) and following distance/braking (Relaxed/Standard/Aggressive) can be controlled independently.':
        'Vibe 风格系统的总开关。关闭时，“Vibe 加速风格”和“跟车距离风格”均不生效，纵向控制使用原厂逻辑。\n\n开启后可分别控制加速行为（经济/标准/运动）和跟车距离/制动（舒适/标准/积极）。',
    'Requires Vibe Personality Controller.\n\nControls acceleration behavior: Eco (efficient), Normal (balanced), Sport (responsive) from Acceleration Personality, and the braking limit from Driving Personality. Only affects ACC (non-End-to-End) acceleration limits.':
        '需先开启“Vibe 驾驶风格控制器”。\n\n根据“加速模式”控制最大加速度（经济/标准/运动），并根据“驾驶风格”控制制动减速度上限。仅在 ACC（非端到端）模式下影响加速度限值。',
    'Requires Vibe Personality Controller.\n\nOverrides the following time gap using Driving Personality: Relaxed 1.40 s, Standard 1.35 s, Aggressive 1.20 s (stock gaps are Relaxed 1.75 s, Standard 1.45 s, Aggressive 1.25 s).':
        '需先开启“Vibe 驾驶风格控制器”。\n\n按“驾驶风格”覆盖跟车时距：舒适 1.40 秒、标准 1.35 秒、积极 1.20 秒（原厂分别为 1.75 / 1.45 / 1.25 秒）。',
    'Toggle visibility of advanced sunnypilot controls.\nThis only toggles the visibility of the controls; it does not toggle the actual control enabled/disabled state.':
        '切换高级 sunnypilot 控制项的显示与隐藏。\n仅控制界面是否显示，不会改变控件对应的实际功能状态。',
    'When toggled on, this creates a prebuilt file to allow accelerated boot times. When toggled off, it immediately removes the prebuilt file so compilation of locally edited cpp files can be made.\n\nTo edit C++ files locally on device, you MUST first turn off this toggle so the changes can recompile.':
        '开启后会创建 prebuilt 文件以加快启动速度；关闭后会立即删除该文件，以便重新编译本地修改的 C++ 文件。\n\n如需在设备上修改 C++ 代码，必须先关闭此开关，否则修改不会重新编译。',
    "Quickboot mode requires updates to be disabled.\nEnable 'Disable Updates' in the Software panel first.":
        '快速启动模式要求先禁用更新。\n请先在“软件”面板中开启“禁用更新”。',
    'Enable Quickboot Mode': '启用快速启动模式',
    'Error Log': '错误日志',
    'View the error log for sunnypilot crashes.': '查看 sunnypilot 崩溃的错误日志。',
    'Enable GitHub runner service': '启用 GitHub Runner 服务',
    'Enables or disables the github runner service.': '启用或禁用 GitHub Runner 服务。',
    'Show Advanced Controls': '显示高级控制项',
    # Merged tabs, Firehose switch, WiFi connected header, home system stats
    'Manual Vehicle Selector': '手动车辆选择',
    'Select vehicle to force fingerprint manually. Colors represent fingerprint status: green = fingerprinted automatically, blue = manually selected, yellow = not fingerprinted.':
        '手动选择车辆以强制指纹匹配。颜色表示指纹状态：绿色 = 自动指纹匹配，蓝色 = 手动选择，黄色 = 未匹配指纹。',
    'Connected to: {}': '已连接：{}',
    'Connecting to: {}': '正在连接：{}',
    'Not connected': '未连接',
    'DISABLED': '已关闭',
    'Firehose Status': 'Firehose 状态',
    'Firehose Segments': 'Firehose 数据段',
    'Firehose Mode maximizes training data uploads to improve openpilot\'s driving models. It is active when connected to an unmetered network and this switch is on. Turn it off to stop this device from participating in Firehose Mode.':
        'Firehose 模式会尽可能上传训练数据以改进 openpilot 驾驶模型。连接非计费网络且本开关开启时处于激活状态。关闭后本设备不再参与 Firehose 模式。',
    'Not available for this vehicle: it uses angle-based steering control, while NNLC only replaces the torque-based lateral controller and requires a matching NNLC model for the car\'s EPS firmware.':
        '此车辆不可用：该车使用角度式转向控制，而 NNLC 仅替换扭矩式横向控制器，且需要与该车 EPS 固件匹配的 NNLC 模型。',
    'Not available for this vehicle: no matching NNLC model was found for this car\'s EPS firmware.':
        '此车辆不可用：未找到与该车 EPS 固件匹配的 NNLC 模型。',
    'CPU': 'CPU',
    'Memory': '内存',
    'Temp': '温度',
    # Vibe tuning sliders + following gap personality
    'Following Gap Personality': '跟车时距风格',
    'Braking Limit': '制动限值',
    'Max Acceleration': '最大加速度',
    'Following Gap (Low Speed)': '跟车时距（低速）',
    'Following Gap (High Speed)': '跟车时距（高速）',
    'Braking deceleration limit for the selected Driving Personality (m/s²). More negative means stronger braking. Used when Vibe Acceleration Personality is enabled.':
        '当前“驾驶风格”对应的制动减速度上限（m/s²），数值越负制动越强。开启“Vibe 加速风格”后生效。',
    'Following gap personality used when Following Distance Personality is enabled. Each personality keeps its own low-speed and high-speed time gaps, which can be adjusted with the +/- buttons below.':
        '开启“跟车距离风格”时使用的跟车时距风格。每种风格都有独立的低速/高速跟车时距，可用下方加减按钮调整。',
    'Following time gap at low speed (up to 19.7 m/s) for the selected Following Gap Personality, in seconds.':
        '当前“跟车时距风格”在低速（不超过 19.7 m/s）时的跟车时距，单位秒。',
    'Following time gap at high speed (22.2 m/s and above) for the selected Following Gap Personality, in seconds.':
        '当前“跟车时距风格”在高速（22.2 m/s 及以上）时的跟车时距，单位秒。',
    'Maximum acceleration at 9 m/s for the selected Acceleration Personality (m/s²). The rest of the acceleration curve is scaled proportionally.':
        '当前“加速模式”在 9 m/s 时的最大加速度（m/s²），其余速度段的加速曲线按比例缩放。',
    'Requires Vibe Personality Controller.\n\nOverrides the following time gap using Driving Personality or the dedicated Following Gap Personality: Relaxed 1.40 s, Standard 1.35 s, Aggressive 1.20 s by default (stock gaps are Relaxed 1.75 s, Standard 1.45 s, Aggressive 1.25 s). The low/high speed gaps are adjustable below.':
        '需先开启“Vibe 驾驶风格控制器”。\n\n按“驾驶风格”或“跟车时距风格”覆盖跟车时距：默认舒适 1.40 秒、标准 1.35 秒、积极 1.20 秒（原厂分别为 1.75 / 1.45 / 1.25 秒）。低速/高速跟车时距可在下方滑块中调整。',
    # Home style cards
    'Driving Style': '驾驶风格',
    'Acceleration Style': '加速风格',
    'Follow {}-{} s | Brake {} m/s^2': '跟车 {}-{} 秒 | 制动 {} m/s²',
    'Max accel {} m/s^2': '最大加速 {} m/s²',
    # Advanced networking
    'Advanced': '高级',
    'Enable Tethering': '启用WiFi热点',
    'Share this device\'s internet connection as a Wi-Fi hotspot.': '将本机网络作为 WiFi 热点共享。',
    'Tethering Password': 'WiFi热点密码',
    'EDIT': '编辑',
    'Password for the Wi-Fi hotspot (at least 8 characters).': 'WiFi 热点密码（至少 8 位）。',
    'Enter new tethering password': '输入新的WiFi热点密码',
    'IP Address': 'IP地址',
    'Enable Roaming': '启用数据漫游',
    'Allow cellular data roaming.': '允许使用手机数据漫游。',
    'APN Setting': 'APN设置',
    'Enter APN': '输入APN',
    'leave blank for automatic configuration': '留空以自动配置',
    'Cellular Metered': '按流量计费的手机移动网络',
    'Prevent large data uploads when on a metered cellular connection': '使用按流量计费的移动网络时阻止大量数据上传',
    'Hidden Network': '隐藏的网络',
    'Connect to a hidden Wi-Fi network by entering its SSID and password.': '输入 SSID 和密码以连接隐藏的 WiFi 网络。',
    'Enter SSID': '输入 SSID',
    'Wi-Fi Network Metered': 'WiFi 网络按流量计费',
    'Prevent large data uploads when on a metered Wi-Fi connection': '使用按流量计费的 WiFi 网络时阻止大量数据上传',
    'default': '默认',
    'metered': '按流量计费',
    'unmetered': '不计流量',
    'HUD Style': 'HUD 皮肤',
    'Disable Cloud Connection (athenad)': '停用云端连接（athenad）',
    'Stop athenad remote access and log uploads. Takes effect within seconds.': '关闭 athenad 远程访问与日志上传，数秒内生效',
    'Classic HUD': '经典 HUD',
    'New HUD': '新版 HUD',
    'Online Navigation (AMap)': '在线导航（高德）',
    'Enable AMap Web Service driving navigation via navd': '启用 navd 高德 Web 服务驾车导航',
    'AMap Web Service Key': '高德 Web 服务 Key',
    'Navigation Destination': '导航目的地',
    'Search Destination by Place Name': '按地名搜索目的地',
    'Search Chinese place names or addresses via AMap': '通过高德搜索中文地名或地址',
    'Coordinates: lon,lat[,name] or place name': '坐标：经度,纬度,名称；或直接输入地名',
    'Phone/PC Input URL': '手机/电脑输入地址',
    'Open this address on a phone or PC to type Chinese place names': '手机或电脑打开此地址，用中文输入法输地名',
    'Auto Adjust Max Speed to Map Limit': '按地图限速自动调节最高限速',
    'Use the navigation/map speed limit as the maximum set speed; fall back to the set speed when no map limit': '有导航或地图限速时自动将最高设定速度调到该限速；无地图限速时使用原设定速度',
    'Select Destination': '选择目的地',
    'Searching...': '搜索中...',
    'AMap key not set': '未设置高德 Key',
    'Place search failed: ': '地名搜索失败：',
    'Set Home Coordinates': '设置家用坐标',
    'Set Work Coordinates': '设置公司坐标',
    'Coordinate format: lon,lat': '坐标格式：经度,纬度',
    'Navigation Offline': '导航离线',
    # New HUD static labels (baked into the CJK atlas to avoid dynamic fonts)
    '分支': '分支',
    '模型': '模型',
    '主机': '主机',
    '前进': '前进',
    '驻车': '驻车',
    '倒车': '倒车',
    '空挡': '空挡',
    '公里/小时': '公里/小时',
    '英里/小时': '英里/小时',
    '当前道路': '当前道路',
    '暂无道路信息': '暂无道路信息',
    '原车转向中': '原车转向中',
    '融合 · 原车主控': '融合 · 原车主控',
    '辅助驾驶中': '辅助驾驶中',
    '设定': '设定',
    '车距': '车距',
    '实角': '实角',
    '左': '左',
    '右': '右',
    '雷达': '雷达',
    '时距': '时距',
    '前车速度': '前车速度',
    '相对': '相对',
    '盲区 左': '盲区 左',
    '盲区 右': '盲区 右',
    '到达': '到达',
    '分钟': '分钟',
    '公里': '公里',
    '米': '米',
    '英尺': '英尺',
    '英里': '英里',
    # bp-7.1 ported onroad / theme / sound / profiler controls
    'Show Turn Signals': '显示转向灯提示',
    'Display on-screen turn signal indicators.': '在屏幕上显示转向灯指示。',
    'Show Blindspot Overlay': '显示盲区叠加提示',
    'Show blindspot screen-edge glow and warning indicators.': '盲区有车时显示屏幕边缘红色警示和图标。',
    'Show Confidence Ball': '显示置信度球',
    'Show confidence indicator based on model disengage predictions.': '根据模型接管预测显示置信度指示条。',
    'Show Steering Arc (Classic HUD)': '显示转向弧线（经典HUD）',
    'Show a steering angle arc on the classic HUD.': '在经典HUD上显示方向盘转角弧线。',
    'Animate Steering Wheel': '方向盘图标随转角旋转',
    'Rotate the steering wheel icon with the steering angle.': '方向盘图标随实际转向角度旋转。',
    'Show Torque Bar': '显示扭矩弧条',
    'Display the curved lateral torque bar at the bottom of the driving view.': '在行车界面底部显示横向扭矩弧条。',
    'Show Lateral Control Mode': '显示横向控制模式',
    'Show the A/C/OP lateral control mode badge on the steering wheel icon.': '在方向盘图标上显示 A/C/OP 横向控制模式角标。',
    'Show Brake Status': '显示刹车状态',
    'Changes the speed color to red when the brake is pressed.': '踩刹车时车速数字变红。',
    'Show G-Force Meter': '显示 G 值表',
    'Displays a g-force meter when onroad.': '行车时显示横向/纵向 G 值指示。',
    'Show Wide Camera at Low Speed': '低速使用广角摄像头',
    'Show the wide camera at low speed.': '低速时切换到广角摄像头视角。',
    'Steering Wheel Icon Style': '方向盘图标样式',
    'Steering wheel icon style used for the onroad engage button.': '行车界面启动按钮使用的方向盘图标样式。',
    'Driver Monitor Icon Style': '驾驶员监测图标样式',
    'Driver monitoring icon style shown onroad.': '行车时显示的驾驶员监测图标样式。',
    'Longitudinal Features:': '纵向功能：',
    'Smart Cruise Control (Vision)': '智能巡航控制（视觉弯道减速）',
    'Predictively slows down before curves using model-predicted lateral acceleration; works with experimental mode.':
      '利用模型预测的横向加速度在入弯前主动减速，建议配合实验模式使用。',
    'Theme Pack': '主题包',
    'Road and steering wheel colour theme.': '道路与方向盘配色主题。',
    'Auto Seasonal Theme': '自动季节主题',
    "Automatically use the seasonal theme for today's date.": '根据当天日期自动切换节日主题。',
    'Use Custom Engage/Disengage Sounds': '使用自定义启动/退出提示音',
    'Replace the stock engage and disengage sounds with a custom pack.': '用自定义音效替换原车启动和退出提示音。',
    'Custom Sound Pack': '自定义提示音包',
    'Engage/disengage sound pack.': '启动/退出提示音音色包。',
    'Enable UI Debug Logging': '启用界面调试日志',
    'Log onroad UI overlay visibility/state transitions to the swaglog.': '将行车界面叠加层的显示/状态变化写入日志。',
    'Startup Profiling': '启动耗时剖析',
    'Log UI startup phase timings to the swaglog.': '将界面启动各阶段耗时写入日志。',
    'Render Profiling': '渲染耗时剖析',
    'Log average/max frame render time every 5 seconds while onroad.': '行车时每5秒记录一次平均/最大渲染帧耗时。',
    'Comma 4': 'Comma 4',
    'Comma 3X': 'Comma 3X',
    'Tesla': 'Tesla',
    'Stock': '原厂',
    '8-Bit Racer': '8位赛车',
    'Christmas Week': '圣诞周',
    'Halloween Week': '万圣节周',
    "Valentine's Day": '情人节',
    'St. Patrick\'s Day': '圣帕特里克节',
    'Easter Week': '复活节周',
    "New Year's": '新年',
    'Independence Day': '独立日',
    'Thanksgiving Week': '感恩节周',
    'Cinco de Mayo': '五月五日节',
    'Veterans Day': '退伍军人节',
    '前车起步': '前车起步',
    '前方限速': '前方限速',
    # Models panel browser + device brightness
    'Available Models': '可用模型',
    'Browse available models, download progress and model status.': '查看可用模型、下载进度与模型状态。',
    'Model Download Status': '模型下载状态',
    'Model Cache Size': '模型缓存大小',
    'Last Model Sync': '上次模型同步',
    'Active Model Runner': '当前模型运行器',
    'Active': '当前使用',
    'Available': '可下载',
    'Downloading': '下载中',
    'Download failed': '下载失败',
    'Download complete': '下载完成',
    'Preparing download...': '正在准备下载...',
    'ETA': '预计',
    'Never': '从未',
    'Recently': '最近',
    'Just now': '刚刚',
    '{} s ago': '{} 秒前',
    'VIEW': '查看',
    'Screen Brightness': '屏幕亮度',
    'Manual screen brightness. Auto follows the ambient light sensor.': '手动设置屏幕亮度；自动模式跟随环境光传感器。',
    'Auto': '自动',
}


def _parse_ts_catalog(path: str) -> dict[str, str]:
  """Fallback: extract source -> translation from the Qt .ts XML file."""
  import xml.etree.ElementTree as ET

  result: dict[str, str] = {}
  try:
    tree = ET.parse(path)
    for msg in tree.iter("message"):
      src = msg.find("source")
      dst = msg.find("translation")
      if src is None or dst is None or not src.text:
        continue
      text = "".join(dst.itertext()).strip()
      if not text or "UNFINISHED" in (dst.attrib.get("type") or ""):
        continue
      result.setdefault(src.text.strip(), text)
  except (ET.ParseError, OSError):
    pass
  return result


@lru_cache(maxsize=8)
def _load_ts_catalog(language: str) -> dict[str, str]:
  """Source -> translation catalog (prebuilt JSON cache, .ts XML fallback).

  Parsing the ~100 KB Qt .ts XML with ElementTree on every cold UI start cost
  ~0.1-0.4 s on comma 3. The bundled <lang>.ts.json is produced from the same
  messages (same ordering / setdefault semantics) and loads in a few ms;
  other languages and older checkouts still parse the .ts as before.
  """
  if not language or language == DEFAULT_LANGUAGE:
    return {}
  path = os.path.join(UI_ROOT, language + ".ts")
  cache_path = path + ".json"
  if os.path.isfile(cache_path):
    try:
      import json
      with open(cache_path, encoding="utf-8") as f:
        data = json.load(f)
      if isinstance(data, dict):
        return {str(k): str(v) for k, v in data.items()}
    except (OSError, ValueError, TypeError):
      pass
  if not os.path.isfile(path):
    return {}
  return _parse_ts_catalog(path)


def current_language() -> str:
  global _UI_LANG_CACHE
  if _UI_LANG_CACHE is not None:
    return _UI_LANG_CACHE
  lang = os.environ.get("BP_UI_LANG", "").strip()
  if not lang:
    try:
      from openpilot.common.params import Params
      lang = Params().get(PARAM_KEY, "") or ""
    except Exception:
      lang = ""
  if isinstance(lang, bytes):
    lang = lang.decode("utf-8", "replace")
  lang = str(lang).strip()
  _UI_LANG_CACHE = lang if lang else DEFAULT_LANGUAGE
  return _UI_LANG_CACHE


def set_language(language: str) -> None:
  global _UI_LANG_CACHE
  _UI_LANG_CACHE = language or DEFAULT_LANGUAGE
  try:
    from openpilot.common.params import Params
    Params().put(PARAM_KEY, _UI_LANG_CACHE)
  except Exception:
    pass
  _load_ts_catalog.cache_clear()
  cjk_font.cache_clear()
  needs_dynamic_font.cache_clear()
  _main_font_codepoints.cache_clear()
  try:
    import pyray as rl
    if rl.is_window_ready():
      clear_dynamic_fonts()
  except Exception:
    pass
  try:
    import pyray as rl
    from openpilot.system.ui.lib.application import gui_app
    if rl.is_window_ready():
      for font in set(gui_app._fonts.values()):
        rl.unload_font(font)
      gui_app._load_fonts()
  except Exception:
    pass


def is_chinese() -> bool:
  return "zh" in current_language().lower()


def tr(text: str) -> str:
  """Translate an English UI string according to LanguageSetting."""
  if not text or not isinstance(text, str):
    return text
  lang = current_language()
  if not lang or lang == DEFAULT_LANGUAGE:
    return text
  if is_chinese():
    if text in ZH_DICT:
      return ZH_DICT[text]
    catalog = _load_ts_catalog(lang)
    if text in catalog:
      return catalog[text]
    return text
  catalog = _load_ts_catalog(lang)
  return catalog.get(text, text)


COMMON_CJK_CHARS = (
  "的一是国在人有中了不这个大为年我会和他以上们来到对十出发行地要时家就说经多也成民新台生业政之美方外能可后过前作进法那而开工分日现公长于三资下都天主二将者总自得事"
  "学部高同电还市全么与当加用最面所百道力动关表重区实里已定员斯但然本合月你理点没机建些因两子产如五统九好报目其展问去文四等名场从特金次期社今北看内利心小正拉元并间"
  "华制通起度湾很海代议立意化明济提达体府样题被万着比情交及克种此第世记际西位南呢尔东入商由投示任界保共什认应果平八相水系信司务受选港设科向六常巴基口军只路它各企做"
  "更计院完解教持使安党想性近联嗯无战程知品车回布门结接话据亚运举物数导增强七决指管至式原活改千先让件亿局少量老治权该领非把技或别视项处调放号组京香团给打术反感手几"
  "己才谈取步她影难流且色观造再林参头争论案何省啊身德首委候星求义续易收官规直约办查集又罗张望空研变支列许始广队众协证贸网士每维价英马书引州太江传格专标确施闻夫山见"
  "带级警女真则光气包需告准整风消访走势历城条族像农银未尼越费陆清预深息阿连呃球况死形往乐洲希伊史觉震创根防除俄究欧构必备节极境继推客土策曾织象命营却儿突值边亲助源"
  "兴快纪片划击听转站容演住图获言育王融较友服供周严钱考律双请护单具师游财另速责失采席李察批线神型澳赛声显环早精份职款复额类米顿火房岸油灾够陈副音识央跟讲宣段居半校"
  "票超革离石判村质注思断响致飞弹坦远勒功爱模即益评健医冲伤韩仍验例仅奇积括底切随厂普念武率满股效装刚态零怎控拿称岁照否孩干止字波破花低威救负白兰存器占热限优算富吗"
  "足古尽病欢午令承虽愿落岛福货担派检料朝晚便河密男税剧升修找属紧暴独停核航乡初须卡铁买害谢依志旅卖讨竞班群楼币抗写留危诉景试语待险层户终角善犯排绝域青讯稳博黑良园"
  "苏故父黄盟龙艺印监甚庭签杀购索帮奖审母乎县眼刻录药馆汉销压卫执炸奥介媒努轻迎播室雄础送吉降状坚荣范兵习免亡充急略洛均舍盛移临牌届扩付测驻烈温红署减埃差售围画吧配"
  "店庆沙错春罪汇吃短互久街脑喜塞换纳劳假爆川阶泽船遭似叫读诺呼毒食束胜疑按藏朋永祖歌野库章哥促康拥叶倒顺逐援挥授顾木申血姆细透适哪邦置镇吸毛典云汽遇哈归绍困纷络版"
  "轮您简涉退秘伯戏瑞板登露靠赖针材启素阳洋礼贷招裁拍贝养瓦楚宁措激吴宝萨私谁追释筑宗松余般禁昨座枪莱巷弄桥架庄屯湖峰岭坪岔沟塘渠堤坂坡堡寨苑坊胡辅枢纽匝盘码屿滩溪"
  "泉池潭峡岩崖洞坑谷坝梁塬岗峦礁闸隧涵沪津渝冀豫辽湘皖鲁浙赣鄂桂甘晋蒙陕闽贵粤琼郡郊左右"
)


def cjk_codepoints() -> str:
  """CJK characters needed by the raylib UI font atlas for the active language.

  Only load the active language's .ts catalog: bundling both Simplified and
  Traditional catalogs doubled the CJK glyph atlas and slowed down C3 startup.
  """
  chars = set("".join(ZH_DICT.values()))
  lang = current_language()
  if "zh" in lang.lower():
    chars.update("".join(_load_ts_catalog(lang).values()))
  # Pre-bake the most frequent Chinese characters plus road/place-name glyphs so
  # dynamic strings (road names, Wi-Fi SSIDs, place names) mostly render from the
  # main atlas without creating a temporary font texture mid-frame while driving.
  # Baking all 3500 common Hanzi at 56pt produced a 4096x4096 atlas and cost
  # ~3.3 s of startup on comma 3, so the set is capped to keep startup fast; rare
  # glyphs still fall back to the bucketed dynamic atlas cache below.
  chars.update(COMMON_CJK_CHARS)
  chars.update("，。：；、！？（）【】「」『』…—·℃%↖↗↑⤴⇧")
  return "".join(c for c in chars if ord(c) > 127)


CJK_FONT_CANDIDATES = (
  "/usr/share/fonts/NotoSansSC-Regular.otf",
  "C:/Windows/Fonts/NotoSansSC-VF.ttf",
  "C:/Windows/Fonts/msyh.ttc",
)


@lru_cache(maxsize=1)
def cjk_font_path() -> str | None:
  for path in CJK_FONT_CANDIDATES:
    if os.path.isfile(path):
      return path
  return None


@lru_cache(maxsize=2)
def cjk_font():
  """Load a Noto Sans CJK font containing the UI glyph set, or None."""
  import pyray as rl

  font_path = cjk_font_path()
  if not font_path:
    return None
  extra = cjk_codepoints()
  all_chars = "".join(chr(c) for c in range(0x20, 0x7F)) + extra
  count = rl.ffi.new("int *", 1)
  cps = rl.load_codepoints(all_chars, count)
  font = rl.load_font_ex(font_path, 64, cps, count[0])
  rl.unload_codepoints(cps)
  rl.set_texture_filter(font.texture, rl.TextureFilter.TEXTURE_FILTER_BILINEAR)
  return font


_DYNAMIC_FONTS: "OrderedDict[tuple[int, str], object]" = OrderedDict()
_DYNAMIC_FONT_CACHE_MAX = 16
_ASCII = "".join(chr(c) for c in range(0x20, 0x7F))


def _load_dynamic_font(text: str, size: int):
  import pyray as rl

  font_path = cjk_font_path()
  if not font_path or not has_cjk(text):
    return None
  chars = "".join(sorted(set(_ASCII + "–✓°…—·“”‘’" + text)))
  count = rl.ffi.new("int *", 1)
  cps = rl.load_codepoints(chars, count)
  font = rl.load_font_ex(font_path, size, cps, count[0])
  rl.unload_codepoints(cps)
  rl.set_texture_filter(font.texture, rl.TextureFilter.TEXTURE_FILTER_BILINEAR)
  return font


def font_for_text(text: str, size: int = 48):
  """Load (and cache) a small CJK font atlas containing just the glyphs in ``text``.

  Used for dynamic strings (Wi-Fi SSIDs, map road names, ...) whose characters
  are not part of the pre-baked UI glyph set.  The cache is bounded and evicted
  fonts are unloaded so repeated lookups do not leak GPU textures.  The cache
  key is the set of non-ASCII characters (not the whole string), so different
  strings made of the same rare glyphs share one atlas.
  """
  import pyray as rl

  chars_sig = "".join(sorted({c for c in text if ord(c) > 127}))
  key = (int(size), chars_sig)
  cached = _DYNAMIC_FONTS.get(key)
  if cached is not None:
    _DYNAMIC_FONTS.move_to_end(key)
    return cached
  font = _load_dynamic_font(text, int(size))
  if font is None:
    return None
  _DYNAMIC_FONTS[key] = font
  while len(_DYNAMIC_FONTS) > _DYNAMIC_FONT_CACHE_MAX:
    _, old = _DYNAMIC_FONTS.popitem(last=False)
    try:
      rl.unload_font(old)
    except Exception:
      pass
  return font


def clear_dynamic_fonts() -> None:
  import pyray as rl

  for font in _DYNAMIC_FONTS.values():
    try:
      rl.unload_font(font)
    except Exception:
      pass
  _DYNAMIC_FONTS.clear()


@lru_cache(maxsize=1)
def _main_font_codepoints() -> frozenset[int]:
  from openpilot.system.ui.widgets.keyboard import KEYBOARD_LAYOUTS

  chars = set(cjk_codepoints()) | set(_ASCII) | set("–✓°")
  for layout in KEYBOARD_LAYOUTS.values():
    for row in layout:
      for key in row:
        chars.update(key)
  return frozenset(ord(c) for c in chars)


@lru_cache(maxsize=256)
def needs_dynamic_font(text: str) -> bool:
  """True if ``text`` contains CJK glyphs missing from the main UI font atlas."""
  if not text or not is_chinese() or not has_cjk(text) or cjk_font_path() is None:
    return False
  loaded = _main_font_codepoints()
  return any(ord(c) > 127 and ord(c) not in loaded for c in text)


def has_cjk(text: str) -> bool:
  return bool(re.search(r"[\u3000-\u9fff\uff00-\uffef]", text or ""))
