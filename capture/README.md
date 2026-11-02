# RGB-D 采集程序（D455 彩色 + 对齐深度 + WiFi，无地点按键）

这一版与 `fyp_capture`（带 P1–P6 地点按键）**分开存放**，旧版不受影响。

## 和旧版的区别

| | fyp_capture（旧版） | **fyp_capture_rgbd（本版）** |
|---|---|---|
| 图像 | 只录彩色 | **彩色 + 对齐到彩色相机的深度**（16 位 PNG），RTAB-Map 和 stella_vslam 的 RGB-D 模式都能直接用 |
| 地点事件 | P1–P6 按键进入/离开 | **去掉**，只保留 M 标记和 Q 结束 |
| 采集中的监控 | 没有，到结束后才知道有没有问题 | **停止控制台**：每秒刷新状态；相机或 WiFi 停住、进程退出、丢帧时**红字报警并蜂鸣**，每 10 秒重复一次 |
| 防休眠 | 没有 | 录制期间禁止系统休眠和关屏，结束后自动恢复 |
| 导出 | 没有 | `export_tum_rgbd.py`：生成 TUM RGB-D 格式的文件列表 |

## 依赖

和旧版相同：`E:\miniconda3\python.exe` 加上 `pyrealsense2`、`numpy`、`Pillow`。D455 要插 **USB 3** 口。

## 多场景

每个采集场景是 `scenes\` 文件夹里的一个 JSON 文件，内容包括：

- 标记点的数量和名称（最多 9 个，必须按 M1、M2……的顺序排列）；
- 起点、每圈怎么接下一圈、终点怎么停；
- 哪些点是"双胞胎"（长得像但不是同一个地方）；
- 路线图文件名。

| 操作 | 命令或做法 |
|---|---|
| 查看已有场景 | `.\start_capture_rgbd.ps1 -ListScenes` |
| **新增场景** | 复制 `scenes\_template.json`，改名为 `scenes\<场景代号>.json`（代号只用英文、数字、下划线），文件里的 `scene_id` 要和文件名一致；有路线图的话放进 `scenes\`，并填写 `route_image` |
| 用某个场景采集 | `-Scene <场景代号>`，默认是 `office_glass_ring`（办公室玻璃走廊环路） |

程序会做这些事：

- 启动时显示该场景的路线说明和标记点列表；控制台按数字键时显示点的名称和"下一个点"；
- **数据按场景分开存放**：`G:\FYP_CAREMA\<场景代号>\rgbd_...`；
- 把当次使用的场景文件**复制进会话目录**（`scene.json` 和 `scene_route.png`），并在元数据里记录它的 SHA256。以后改了场景文件，旧数据用的是哪个版本也查得到；
- 验收时按场景检查：有没有从没按过的标记点、圈数是否达到计划圈数。

## 拍新场景（先拍后标注）

不用提前写场景文件，现场自己决定 M 点，拍完再看图标注：

```
powershell -ExecutionPolicy Bypass -File .\start_capture_rgbd.ps1 -Scene my_scene -Markers 6 -Kind test
```

- 场景代号只用英文、数字和下划线；
- 第一次使用某个新代号时，程序会自动生成 `scenes\<代号>.json`，标记点名称都是"待标注"。以后同一个场景直接用 `-Scene <代号>` 就行，**编号保持一致**；
- 按键示例：`1 2 3 4 5 6 | 1 2 3 4 5 6 | 1 2 3 4 5 6 | Q Y`。

**必须遵守的规则**（否则标签没法用）：

1. **同一个数字始终对应同一个物理位置**，每一圈都一样；同一场景以后再采也一样；
2. 到点后按**行进方向**站好（朝向和第一圈相同），停约 2 秒再按数字；
3. **开始前就定好点的数量** `-Markers N`，这样程序才能检查顺序；
4. 建议走 **3 圈以上**（只走 2 圈的话，每个点只有一次回访）；
5. 结束：按 Q 再按 Y；最好回到起点，朝向和出发时一致；
6. **在记录表里给每个点写一句话**（例如"M3 打印机旁"），事后看图标注时用来核对。

**拍完之后**：

```
python extract_marker_frames.py --session-dir G:\FYP_CAREMA\my_scene\rgbd_...
```

这会在 `derived\marker_review\` 里为每个 M 点生成一张拼图（每行一圈，每列是按键前 1 秒、按键时、按键后 1 秒），外加一张总览图和 `marker_presses.csv`，**原始图片不会被修改**。

把这些拼图发给 Claude，由 Claude 标注每个点的特征，并检查：

- 同一个编号在每一圈是不是同一个地方；
- 哪些点是"长得像但不是同一个地方"的双胞胎。

标注结果写回 `scenes\<代号>.json`。各会话目录里的 `scene.json` 保留采集时的原样，不做修改。

## 启动

```
powershell -ExecutionPolicy Bypass -File .\start_capture_rgbd.ps1 -ListScenes
powershell -ExecutionPolicy Bypass -File .\start_capture_rgbd.ps1 -Scene office_glass_ring -Kind test      # 先短测试
powershell -ExecutionPolicy Bypass -File .\start_capture_rgbd.ps1 -Scene office_glass_ring -Kind formal    # 正式采集（必须用电池）
```

参数：

- `-CameraFps 30`：可选 6/15/30；
- `-NoDepth`：只录彩色；
- `-MaxSeconds 2400`：安全超时；
- `-ExpectedSeconds 900`：只用于检查磁盘空间。

**同时录 CSI（双板方案，见 `D:\FYP_File\fyp_csi\README.md`）**：
```
powershell -ExecutionPolicy Bypass -File .\start_capture_rgbd.ps1 -Scene my_scene -Kind test -CsiPort COM7 -CsiAnchorNote "发射端位置描述"
```
- `-CsiPort`：接收板所在的 COM 口，在设备管理器里显示为"USB 串行设备"。不加这个参数就不录 CSI，和原来的用法完全一样。
- `-CsiAnchorMac`：发射板的 MAC，默认是 `e8:f6:0a:fc:bb:94`。
- `-CsiAnchorNote`：发射板放在哪里，写清楚房间、家具、高度和朝向。不填的话启动时会提示输入。同一个场景的所有会话，这个位置必须一样。
- 启动前会检查 COM 口是否存在。启动后 20 s 内必须收到发射板的包，否则全部停止并提示（通常是发射端没电或超出范围）。
- 停止控制台的状态行会多一段 `CSI anchor xx/s  -xx dBm`：
  - 低于 20/s 时变黄，不响铃，因为离发射端远时出现这种情况是正常的；
  - 接收板被拔掉或 CSI 程序退出时，红色报警并响铃。
- 会话目录里会多出这些文件：
  - `csi.csv`（每条 CSI，`host_utc_ns` 和 WiFi 用同一个时钟）；
  - `csi_events.csv`、`csi_meta.json`、`csi_status.json`；
  - `csi_stdout.txt`、`csi_stderr.txt`。
- 自动验收里会多一行 `csi`：
  - 记录数、发射端包率、相机时间里能收到发射端的比例、RSSI 中位数、丢包数；
  - 能收到的比例低于 80% 时给出 WARN。
- 不要同时打开 `idf.py monitor`。同一个 COM 口只能被一个程序占用。

**保存位置**：默认 `G:\FYP_CAREMA`（用 `-BaseDir` 可以改）。

**磁盘**：彩色约 0.56 MB/帧，深度 PNG 估计约 0.35 MB/帧，30 fps 合计约 **28 MB/s，每分钟约 1.6 GB**。深度的数值是估计值，第一次测试后看实际大小再调整。

## 操作

1. 输入 `YES`，等出现 **ALL STREAMS RUNNING**；
2. 控制台每秒显示：已录时间、帧数、写盘队列、丢帧数、WiFi 扫描次数。**出现红字 ALERT 时，停下来检查相机线和电脑**；
3. **路线标记点**（见 `CAPTURE_ROUTE.png` 和 `CAPTURE_PROTOCOL.md`）：走到 M1–M6 时，按行进方向站好，停约 2 秒，再按**对应的数字键 `1`–`6`**。
   - 屏幕会显示当前是第几圈、下一个应该是哪个点；
   - 按的顺序和预期不一致时，**照样记录**，但用黄字提示，并在文件里标记 `out_of_order`，程序不会替你猜；
   - 按错了就按 `U` 撤销上一次（只是多写一条 UNDO 记录，不删除任何东西）；
   - `M`：不带编号的普通标记；
   - 标记点的数量和名称由场景文件决定；
4. 走完后按 `Q`，再按 `Y` 结束。相机把队列里的图全部写盘，WiFi 做完最后一次扫描，然后自动验收；
5. 如果控制台意外退出，相机和 WiFi **不会自动停止**，需要输入 `STOP` 才结束。

## 会话目录

```
G:\FYP_CAREMA\<场景代号>\rgbd_YYYYMMDD_HHMMSS_mmm_xxxxxxxx/
├── scene.json, scene_route.png      本次使用的场景定义（采集时复制，之后不再修改）
├── camera/
│   ├── rgb/000000.png ...          彩色，640×480 RGB
│   ├── depth/000000.png ...        16 位深度，已对齐到彩色相机；数值 × depth_scale = 米；0 表示没有测到深度
│   ├── frames.csv
│   ├── dropped_frames.csv
│   ├── camera_meta.json            彩色内参、depth_scale、depth_factor、原始深度内参、深度到彩色的外参
│   └── status.json                 心跳文件（给控制台用）
├── wifi_scans.csv / wifi_scan_log.csv / wifi_meta.json / wifi_status.json
├── session_events.csv              START / MARKER(带 marker_id、loop) / UNDO / MARK / ALERT / STOP
├── STOP_REQUESTED, capture_metadata.json, capture_summary.json, *_stdout.txt, *_stderr.txt
└── derived/tum_rgbd/               （运行 export_tum_rgbd.py 后才有）
```

## frames.csv 字段

在旧版字段基础上增加了 `depth_filename`、`depth_frame_number`、`depth_rs_timestamp_ms`。同一行的彩色图和深度图来自**同一组帧**，深度已经对齐到彩色。

## 导出给 SLAM 用

```
python export_tum_rgbd.py --session-dir G:\FYP_CAREMA\rgbd_...
```

生成 `rgb.txt`、`depth.txt`、`associations.txt` 和 `camera.json`，**不复制、不修改任何图像**。

- 时间戳默认用 `host_utc_ns`，和 WiFi 是同一个时钟；
- **深度系数**：TUM 官方数据是 5000，本数据一般是 **1000**（见 `camera.json`），在 stella_vslam 或 RTAB-Map 里要设成对应的值；
- **畸变系数**：camera.json 里原样复制了 RealSense 的系数，用作 OpenCV 的 k1 k2 p1 p2 k3 之前要先确认模型是否对应。

## 自动验收

规则和旧版相同，另外增加：

- 深度 PNG 缺失 → **FAIL**；有帧组没有深度图 → WARN；
- 写盘数量必须等于 frames.csv 里列出的彩色图 + 深度图总数，否则 **FAIL**；
- 没有通过 Q + Y 结束（缺少 STOP 事件）→ **FAIL**；
- 采集过程中出现过实时报警 → WARN，并列出报警内容。

## 测试状态（2026-10-29）

写这一版时**相机没有连接**，只做了：

- 语法检查；
- 16 位 PNG 读写一致性测试；
- WiFi 部分的运行测试。

**相机 + 深度部分还没有实测**，第一次使用请先用 `-Kind test` 跑 1–2 分钟，看验收结果、实际帧率和每秒占用的磁盘空间。
