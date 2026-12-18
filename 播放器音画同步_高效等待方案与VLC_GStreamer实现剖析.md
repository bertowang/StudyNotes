# 播放器音画同步：高效等待（sleep）方案与 VLC / GStreamer 实现剖析

> 适用平台：iOS / Android / Windows
> 场景：按 PTS 让某帧「等到到达时刻再渲染」，以及音频 / 视频线程间的相互等待
> 核心纪律：**绝对时刻 + 可阻塞（可取消）原语 + 醒来二次校验 + late 丢帧**，全程挂起不忙等
> 阅读顺序：先看 §0 结论速览建立全局，再用 §1–§2 理解「为什么」，§3–§4 看「怎么做」，§5–§6 对照两个开源实现，§7–§9 落到自研与现成方案选型。

---

## 0. 结论速览

| 问题 | 结论 |
|---|---|
| 能不能用 `while(now<pts) usleep(1)`？ | **不能**。三平台都是反模式：高频 syscall + 上下文切换 + 烧核费电 + PTS 漂移 |
| iOS 主路径 | `pthread_cond_timedwait(绝对 timespec)` → `__ulock_wait2(ULF_DEADLINE)` / `__psynch_cvwait`；最薄写法 `mach_wait_until(绝对 tick)` |
| Android 主路径 | `pthread_cond_timedwait(绝对, CLOCK_MONOTONIC)` → `futex(FUTEX_WAIT_BITSET)` + hrtimer |
| Windows 主路径 | `WaitForSingleObject(HR WaitableTimer 绝对)`，或 `SleepConditionVariableSRW` / `std::condition_variable::wait_until` |
| VLC 实际 | `vlc_cond_timedwait(绝对 vlc_tick)` → `pthread_cond_timedwait` → ulock/psynch（**不是**裸 `mach_wait_until`） |
| GStreamer 实际 | `gst_clock_id_wait(绝对 ClockID)` → `gst_poll_wait` → `poll/select`（**不是**裸 `mach_wait_until`） |

**共同点**：语义上都是「绝对时刻阻塞等待」，内核都用 timer 挂起线程；`mach_wait_until` 只是 Darwin 上这些原语底下可能的机器码，不是开源播放器 API 层的选择。

> 一句话记住：**等待的正确答案是「挂起到 deadline，被唤醒后校验」，而不是「反复短睡直到 deadline」。** 下文解释这句话的每一半为什么都不可省。

---

## 1. 反模式：为什么轮询睡眠是错的

```c
// ❌ 错误示范
while (now_ns() < pts_ns) {
    usleep(1);   // 或 Sleep(1) / [NSThread sleepForTimeInterval:]
}
render();
```

这段代码"能跑"，但在工程上处处是坑：

1. **忙等式轮询**：把「等时间」写成「高频系统调用 + 调度往返」。`usleep(1)` 请求 1µs，实际精度受 tick / hrtimer 影响，往往睡 50~200µs（Windows 默认更夸张，见 §4），一帧内切换几十上百次。
2. **烧核 + 费电**：线程反复就绪 / 挂起，阻止 CPU 进 idle，DVFS 拉高频；Instruments / perf 里样本全挂在 sleep 符号下，看起来像「sleep 吃 CPU」。
3. **PTS 漂移**：相对 sleep 的调度延迟会**逐帧累积**，音画越走越偏——这是最隐蔽也最致命的问题（原理见 §2.2）。
4. **不可取消**：flush / pause / seek 时无法打断，只能等循环自己醒，响应迟钝。

**正确方向**：把「轮询」换成「一次挂到绝对 deadline，被信号或到期唤醒，醒来校验」。接下来先讲清这套做法背后的五条原理。

---

## 2. 核心原理：五条纪律背后的「为什么」

§0 的纪律不是教条，每一条都对应一个具体的失效场景。理解「为什么」，才能在平台差异里做对取舍。

### 2.1 为什么用单调钟，不用墙钟

墙钟（`gettimeofday` / `CFAbsoluteTimeGetCurrent` / `NSDate`）会被 NTP 校时、夏令时、用户改时间**回拨或跳跃**。若拿它当 PTS 基准：

- 一次 NTP 回拨 200ms，等待线程会以为「还没到点」多睡 200ms，或直接「已经超时」把帧全丢；
- 音画两边的 PTS 若引用了不同时刻的墙钟读数，会凭空多出一个偏置。

单调钟（iOS `mach_absolute_time`、Android/Linux `CLOCK_MONOTONIC`、Windows `QPC`）**只前进、不受外部校时影响**。播放器只需要知道「还要再等多久」，永远不需要知道「现在几点」——所以单调钟是唯一正确的横轴。

### 2.2 为什么等「绝对 deadline」而不是「相对 delta」

设帧的目标时刻是 `pts`，当前时刻 `now`。两种写法：

- **相对**：`sleep(pts - now)`。若这次 sleep 因调度晚醒了 3ms，下一帧基于同样方式再晚 3ms，误差**单向累积**（正是 §1 的 PTS 漂移）。
- **绝对**：`wait_until(pts)`。醒来后重新读钟与 `pts` 比——即使晚醒，也不会把这次误差带进下一次等待，因为目标时刻是固定的绝对点。

绝对语义让「迟到」成为可观测、可丢弃的事件，而不是悄悄累积的偏移。**这是从「会漂」到「不漂」的关键一步。**

### 2.3 为什么原语必须可取消

flush / pause / seek / 停止播放时，等待线程可能正挂在几十毫秒甚至更长的 deadline 上。如果原语不可取消，控制线程只能干等它自然醒来，表现为「点暂停没反应」「seek 后画面卡住」。

因此等待必须能被外部事件**立即打断**：条件变量用 `signal/broadcast`，定时器用 `cancel`，event 用 `set`。这也解释了为什么开源播放器都选 `cond_timedwait` / `clock_id_wait` 这类「可 signal 的等待」，而不是裸 `sleep`。

### 2.4 为什么醒来要二次校验

线程被唤醒不等于「到点了」——可能是：

- **伪唤醒**（spurious wakeup）：条件变量允许无理由醒来；
- **被信号唤醒**：flush/pause 触发的 broadcast；
- **提前唤醒**：系统 timer 精度或实现细节导致早到。

所以醒来后必须**重新读钟**判断 `now >= deadline`：没到点就继续等，到点了才渲染，被取消了就退出。这个 `while (未到点 && 未取消) wait` 循环是所有正确实现的标配。

### 2.5 为什么 late 要丢帧、不补睡

若一帧已经晚于 `pts`（`now > pts`），说明它错过了显示窗口。此时若还「补足睡眠」或硬追，会把落下的帧全部堆积到未来，形成**追赶雪崩**——越补越堵，音画彻底脱节。

正确做法：超过一个帧间隔就直接渲染或丢弃，让时间轴「轻装前进」。丢的是已经无意义的过期帧，保住的是后续帧的准时。

### 2.6 为什么只在尾段自旋

阻塞原语（cond/timer）唤醒有延迟（µs~ms 级），对需要精确对齐 vsync 的场景，纯阻塞可能总是晚一点点。但全程自旋又烧核。

折中：**主体用阻塞挂起**，只在剩余时间进入一个极短窗口（~100µs–1ms）后才小自旋 + `sched_yield` / `SwitchToThread` 收尾。自旋是 bounded 的，只用于最后的精度补偿，绝不用来等整帧。

---

## 3. 等待机制的数据流（从取帧到渲染）

理解了原理，看实现就容易了。一个等待流程本质是四步流水线：

```text
① 取帧并换算 deadline：pts（单调钟绝对时刻）
        ↓ 判断早晚
② 分支：早 → 挂起到 deadline；晚(late) → 跳过等待
        ↓ 被唤醒（到期 / 取消 / 伪唤醒）
③ 二次校验：now ≥ deadline 且未取消？
        ↓
④ 执行：到点渲染 / late 丢弃 / 取消退出
```

### 3.1 一个等待对象的职责（接口，非完整实现）

自研时不必照抄平台代码，先把「等待对象」该提供什么想清楚：

```text
waiter_init()                          建立钟 + 可取消等待句柄
waiter_abort()                         flush/pause/seek 调用：置取消位 + 唤醒所有等待者
waiter_wait_until(deadline, spin_tail) 挂起到绝对 deadline，返回「到点 / 被取消」
```

关键在 `waiter_wait_until` 的内部循环，三平台是同一个骨架（原理对应 §2.3/§2.4/§2.6）：

```text
lock
while (未取消 && now < deadline):
    if (remain <= spin_tail): break     # 进入尾段自旋
    timedwait(到 deadline)              # 可取消的阻塞原语（见 §4）
unlock
if (未取消): 尾段小自旋 + yield 到 deadline
return 取消 ? -1 : 0
```

> 这份骨架就是 §1 错误代码的正解：把「反复短睡」换成「一次挂起 + 循环校验」。平台差异只体现在 `timedwait` 具体调谁。

### 3.2 渲染线程使用范式（含 late 丢帧）

```c
frame_t *f = fifo_pop(ctx->fifo);          // 取帧
int64_t pts = to_monotonic(f->pts_ns);     // 换算为单调钟绝对时刻
int64_t now = clock_now_ns();

if (pts > now + EARLY_THRESHOLD)           // 明显早：挂起等
    if (waiter_wait_until(w, pts, spin_tail) < 0)
        continue;                          // 被 flush/pause 打断

if (clock_now_ns() - pts > frame_interval) // late：超过一帧间隔
    drop_frame(f); continue;            //   直接丢，不补睡（§2.5）
render_frame(f);                           // 到点渲染
```

### 3.3 音画「相互等待」的三种协同

1. **音频为主时钟（最常见）**：视频线程按 `video_pts vs audio_clock` 算出 deadline 后调用等待；音频回调只推进 `audio_clock`（原子读写），**不阻塞**。绝大多数播放器走这条。
2. **视频为主时钟（录音 / 推流）**：音频出块线程等 `audio_pts vs video_clock`；视频渲染线程每渲一帧更新 `video_clock`。
3. **统一取消通道**：flush / pause / seek 由控制线程调用 `waiter_abort()`，一次打断所有等待者，避免各线程各自轮询状态位（§2.3）。

---

## 4. 三平台落地差异

原理相同，落地的差别只在「单调钟怎么读」和「阻塞原语用谁」。代码细节不必记，按表查即可。

| 平台 | 单调钟 | 阻塞原语（绝对 deadline） | 尾段让出 | 底层机制 |
|---|---|---|---|---|
| iOS / macOS | `mach_absolute_time()` + `mach_timebase_info` 换算 | `pthread_cond_timedwait(绝对 timespec)` | `sched_yield()` | `__ulock_wait2(ULF_DEADLINE)` / `__psynch_cvwait` |
| Android / Linux | `CLOCK_MONOTONIC` | `pthread_cond_timedwait(绝对, CLOCK_MONOTONIC)` | `sched_yield()` | `futex(FUTEX_WAIT_BITSET)` + hrtimer |
| Windows | `QueryPerformanceCounter` | `WaitForSingleObject(HR WaitableTimer)` / `SleepConditionVariableSRW` | `SwitchToThread()` | 内核绝对 timer / keyed event |
| 跨平台 C++ | `steady_clock` | `std::condition_variable::wait_until` | `this_thread::yield()` | 各平台上述原语 |

**两个平台坑**：

- **Apple 的 timespec 是墙钟语义**：Darwin 的 `pthread_cond_timedwait` 默认吃 REALTIME 绝对时间，需把「单调钟算出的相对 delta」叠到墙钟上转成 timespec；Android/Bionic 的 `pthread_cond_timedwait` 则强制 `CLOCK_MONOTONIC`，可直接传单调绝对时刻。这个差异是跨平台最易踩的坑。
- **Windows 的 `Sleep(1)` 陷阱**：默认系统 tick ≈15.6ms，`timeBeginPeriod(1)` 虽可到 ~1ms 但改的是全局 tick、费电。逐帧 PTS 对齐请用高分辨率 Waitable Timer，别靠 `Sleep`。

> 表中原语的差异只是「入口」，§2 的五条纪律在三个平台上一模一样——**换平台只换原语，不换原理**。

---

## 5. VLC 真实实现剖析

### 5.1 同步架构

- `src/clock/` 的 `vlc_clock` 统一管理时间基准：demux 报 PCR，各输出按自己 PTS 到点呈现，音频输出反向控制解码节奏。
- 视频输出线程（vout）：从 picture fifo 取帧 → 问 clock「这帧该几点显示」→ **在 clock 上 wait 到那个绝对 tick** → 渲染。
- 这条链正是 §3.1 流水线的工程化：`vlc_clock_ConvertToSystem()` 把 PTS 翻译成 host time 绝对 tick，vout 等到该 tick（原理见 §2.2）。

### 5.2 等待原语（iOS / 跨平台）

- 时钟：`mdate()` / `vlc_tick_now()`，Darwin 下底层是 `mach_absolute_time` + timebase 换算（对应 §2.1）。
- 等待：**`vlc_cond_timedwait(cond, mutex, vlc_tick_t deadline)`**，`deadline` 是绝对 tick；`src/darwin/thread.c` 把 tick 转成 `struct timespec` 后调 **`pthread_cond_timedwait`**（可取消，对应 §2.3/§2.4）。
- iOS AVSampleBufferOutput 路径同样是 `vlc_cond_timedwait(&_bufferWait,&_bufferLock,deadline)` 等到启动时刻。

> 注意：VLC **不直接调** `mach_wait_until`。它是用户态最薄的原语，但缺少「可 signal 取消」这层封装（§2.3），所以 VLC 选了 cond_timedwait。

### 5.3 底层落到哪（Darwin）

```text
vlc_cond_timedwait(绝对 vlc_tick)
  └ pthread_cond_timedwait(绝对 timespec)
       └ __ulock_wait2(ULF_DEADLINE)   [XNU 7195+ / iOS 11.0.1+ 快路径，直接吃 mach 绝对 tick]
         或 __psynch_cvwait            [慢路径 / 兼容]
       └ 内核：线程 park + hrtimer 绝对 timer，到期或 signal 唤醒
```

条件变量本身不自适应自旋（自旋仅用于 unfair lock 争用，≤20µs）——与 §2.6 的「主体阻塞」一致。

### 5.4 iOS 音频时钟特例

CoreAudio render callback 默认 1024 帧，熄屏变 4096 帧（≈88ms）；超过 `AOUT_MAX_PTS_DELAY`(60ms) 时关掉 TimeGet 同步，避免高频重采样抖动。即 iOS 端更倾向「**音频块级粗同步 + vout 线程 cond 等 deadline**」，而非逐帧微秒自旋——这是 §2.6「不为微秒精度牺牲功耗」的取舍。

### 5.5 自研参考：从 VLC 抄什么

- **可直接用的 API**：若你基于 VLC 二次开发（写自己的 vout / aout 模块），用 `vlc_cond_timedwait` + `vlc_tick_now()` + `vlc_clock_ConvertToSystem()`，不要自己造等待；这些封装已经把 §2 的纪律做全了。
- **自研时借鉴的设计**（不 link VLC 也能用）：
  1. 绝对 tick 语义的时钟抽象（§2.1/§2.2）；
  2. 「等 Deadline 而非 sleep」+ 可 signal 取消的 cond 封装（§2.3/§2.4）；
  3. late 直接渲 / 丢、不补睡（§2.5）；
  4. 音频块级粗同步 + 熄屏降频的功耗策略（§5.4）。
- **不要抄的**：VLC 内部 `vlc_clock` 与 demux 的 PCR 耦合是为直播/TS 设计的；本地点播自研没必要引入这套复杂度（见姊妹篇《播放器音画同步设计与实现》§9）。

---

## 6. GStreamer 真实实现剖析

### 6.1 同步架构

- Pipeline 选一个 **GstClock**（系统单调钟 / 音频设备钟 / 网络 RTP 钟），元素共享 clock + base_time。
- Buffer 带 PTS + SEGMENT → `running_time = absolute_time - base_time`（把绝对时刻翻译成管道内统一横轴，对应 §2.1）。
- **sink 元素负责同步**：`gst_base_sink_do_sync` → `gst_base_sink_wait_clock` → `gst_clock_id_wait(id, &jitter)`。

### 6.2 等待原语

- `gst_clock_id_wait` 是 Clock 子类虚函数；SystemClock 默认把「等到 ClockID 的绝对 running_time」换成**相对 timeout**，调 **`gst_poll_wait(set, timeout_ns)`**。
- `gst/gstpoll.c` 按编译期选择后端：`ppoll` / `poll` / `select` / (Windows) WSAWait；Darwin 上通常落 `poll`/`select` 带 timeout。
- 返回 `jitter`（早/晚 ns），basesink 据此决定「准点渲染 / 丢帧 / 标 late」——这正是 §2.4「醒来校验」和 §2.5「late 处理」的落地。

### 6.3 真实调用栈

```text
gst_base_sink_chain
 └ gst_base_sink_do_sync
    └ gst_base_sink_wait_clock
       └ gst_clock_id_wait           [绝对 ClockID，可 unschedule 取消]
          └ gst_system_clock_id_wait_jitter
             └ gst_poll_wait(timeout) [内核 timer 挂起，或 fd 事件提前唤醒]
```

### 6.4 底层落到哪

- `poll`/`select`/`ppoll` 带相对 timeout → 内核转 timer 挂起线程（Linux hrtimer、XNU mach 绝对 timer），到期或 fd 事件唤醒。
- 不是用户态 `mach_wait_until`，但内核机制同源。
- 可取消（§2.3）：`gst_clock_id_unschedule()` 或往 poll 的 control socket/fd 写字节唤醒。

### 6.5 iOS 特例

视频 sink 常为自定义 `glimagesink` / `appsink`+CAEAGLLayer；若接 `CADisplayLink`，sink「不等满」而是在 vsync 回调里比对 `gst_clock_get_time()`：早了 return 等下次 vsync，晚了直接渲——**用 vsync 节拍替代精细 sleep**，连 `gst_clock_id_wait` 都不调（§2.6 的极致省电版）。

### 6.6 自研参考：从 GStreamer 抄什么

- **可直接用的 API**：若采用 GStreamer 框架，直接用 `gst_clock_get_time()` 取时钟、`gst_clock_id_wait()` / `gst_clock_id_unschedule()` 做可取消等待；写自定义 sink 时继承 `GstBaseSink`，同步逻辑框架已替你做好，只需实现 `render` 回调。
- **自研时借鉴的设计**（不引入 GST 也能用）：
  1. **ClockID 绝对时刻语义** + jitter 反馈驱动 late/丢帧（§2.2/§2.5）——比「返回 bool」的信息更丰富，自研等待接口也可返回「早/晚多少」；
  2. **fd + 时间混合等待**（`gst_poll_wait`）：同时等网络包/IPC 和时间到，适合 demux/sink 混合事件，比「时间等待 + 另开线程等 IO」干净；
  3. **vsync 回调比对时钟**（§6.5）：把「等」外包给显示节拍，CPU 最低，适合移动省电；
  4. base_time + running_time 的双层时间轴：绝对时间与管道内相对时间分离，多处流同步时很有用。
- **取舍**：GStreamer 的 `poll` 精度是 ms 级截断，对 60fps 够用；若做高刷 / VR 需要 µs 对齐，参照 §2.6 加尾段自旋，或走专门的 vsync 路径。

---

## 7. VLC vs GStreamer 对照

| 维度 | VLC | GStreamer |
|---|---|---|
| 播放器 API | `vlc_cond_timedwait(绝对 vlc_tick)` | `gst_clock_id_wait(绝对 ClockID)` |
| 中间层 | `pthread_cond_timedwait(绝对 timespec)` | `gst_poll_wait(相对 ns)` |
| libc 原语(Apple) | `__ulock_wait2(ULF_DEADLINE)` / `__psynch_cvwait` | `poll/select` 相对超时 |
| 内核挂起机制 | mach 绝对 timer + 线程 park | mach 绝对 timer + 线程 park（经 poll 入口） |
| 用户态 `mach_wait_until` | ❌ 不直接调 | ❌ 不直接调 |
| 忙等 | ❌ | ❌ |
| 可取消(flush/pause) | ✅ cond signal | ✅ clock_id_unschedule / fd 唤醒 |
| 逐帧精度 | 高（ulock deadline 少一层转换） | 中（poll ms 截断，通常够 60fps） |
| 多事件源 | 只等时间 | 时间 + fd（网络/demux） |

**共同纪律**：绝对时刻 + 可阻塞可取消原语 + 醒来校验 jitter/late；主路径都没有裸 `usleep` 轮询。差异只在「等时间」还是「时间 + fd」，以及精度 / 功耗的取舍——对应 §2.6。

---

## 8. 自研指南：怎么落地到自己的播放器

§2 的纪律是「道」，§5/§6 是「术」。这一节把两者合并成可执行的选型。

### 8.1 三条路径先选一条

| 你的情况 | 路径 | 做法 |
|---|---|---|
| 项目已用 GStreamer | **用框架 API** | 继承 `GstBaseSink`，用 `GstClock`，同步交给框架（§6.6） |
| 基于 VLC 二次开发 | **用 VLC API** | 写 vout/aout 模块，用 `vlc_cond_timedwait` + `vlc_clock`（§5.5） |
| 完全自研（无框架） | **借鉴设计自己写** | 按 §3 的等待对象 + §2 的五条纪律实现（§8.3） |

### 8.2 直接用框架 API 的要点

**GStreamer（公开 API，可直接用）**

```c
GstClock *clock = gst_pipeline_get_clock(GST_PIPELINE(pipeline));
GstClockTime now = gst_clock_get_time(clock);           // 单调钟绝对时刻
GstClockID id = gst_clock_new_single_shot_id(clock, deadline);
GstClockReturn r = gst_clock_id_wait_jitter(id, &jitter, NULL); // 可取消等待
// flush 时：gst_clock_id_unschedule(id);  唤醒等待线程
```

要点：`deadline` 用绝对 running_time（§2.2）；检查 `jitter` 与 `r`（超时/取消）做 late 与中断处理（§2.4/§2.5）；flush 必调 `unschedule`（§2.3）。自定义 sink 继承 `GstBaseSink` 时，这些框架已封装，只实现渲染回调即可。

**VLC（内部 API，二次开发时用）**

```c
vlc_tick_t deadline = vlc_clock_ConvertToSystem(clock, now, pts, rate);
while (!cancelled && vlc_tick_now() < deadline)
    vlc_cond_timedwait(&wait, &lock, deadline);   // 可取消的绝对等待
// flush 时：vlc_cond_broadcast(&wait);  唤醒
```

要点：`ConvertToSystem` 把 PTS 翻成绝对 host tick；`vlc_cond_timedwait` 吃绝对 tick、可被 broadcast 打断；醒来重新读 `vlc_tick_now()` 校验（§2.4）。

### 8.3 完全自研：最小可用骨架

不依赖任何框架时，按这份清单实现，逐条对应 §2 的原理：

1. **统一单调钟**（§2.1）：iOS `mach_absolute_time`+timebase、Android/Linux `CLOCK_MONOTONIC`、Windows `QPC`，对外只暴露 `now_ns()` 一个函数。
2. **绝对 deadline**（§2.2）：PTS 换算成单调钟绝对时刻，禁止 `sleep(pts-now)`。
3. **可取消等待对象**（§2.3）：`wait_until(deadline)` + `abort()`，底层用 cond_timedwait / WaitableTimer / GstClock 任一。
4. **二次校验循环**（§2.4）：`while (!abort && now < deadline) wait_until(deadline)`。
5. **late 丢帧**（§2.5）：`now - pts > 一帧间隔` 就直接渲/丢，不补睡。
6. **尾段自旋**（§2.6，可选）：剩 <500µs 才自转 + yield，用于卡 vsync。
7. **省电路径**（§6.5，可选）：移动端视频侧改 vsync 回调里比对时钟，把等待外包给显示节拍。

这七条做全，等待部分就达到了 VLC / GStreamer 的工程水准；剩下的差异只是精度与功耗的取舍。

### 8.4 一句话决策

> 只等时间、要最高精度 → `mach_wait_until` / HR Waitable Timer；要可取消 → cond_timedwait（抄 VLC）；要等 fd + 时间 → poll/select（抄 GST）；要最省电 → vsync 回调比对时钟。**但无论选哪个，§2 的五条纪律一条都不能省。**

### 8.5 具体路径：FFmpeg lib 自研播放器怎么选等待库

一个常见场景：解码 / 封装 / 重采样用 FFmpeg 的 lib（`libavcodec` / `libavformat` / `libswresample`），渲染同步自己写。此时等待库怎么选？

**结论**：播放器主体用 C++ → **`std::condition_variable` + 统一单调钟**；纯 C → **GLib `g_cond_wait_until`** 或自己薄封装 `pthread_cond_timedwait`。FFmpeg 本身不提供"高效等待"库（`av_usleep` 是相对睡眠，别用），但它提供单调钟 `av_gettime_relative()`（微秒、跨平台），正好当统一时基。

**为什么这个组合**：FFmpeg 不管渲染同步——FFplay 的等待靠 SDL 的 `SDL_CondWaitTimeout`（相对超时、ms 精度，只够凑合）。主体是 C++ 就用标准库，零额外依赖、跨平台一致性远好于自己封装各平台原语；时钟直接用 FFmpeg 已有的 `av_gettime_relative()`，省掉三平台时钟抽象。

**必须注意的坑：两个钟不能混用**。`std::condition_variable::wait_until` 吃 `steady_clock::time_point`，而 `av_gettime_relative()` 是**另一个单调钟**（原点不同）。不能用后者算 deadline 再直接喂给前者。正确做法是全程只用**一个钟**：

```cpp
// 唯一时基：av_gettime_relative()（微秒，单调）
int64_t deadlineUs = av_gettime_relative() + ptsDelayUs;

std::unique_lock<std::mutex> lk(mtx);
while (!abort && av_gettime_relative() < deadlineUs) {
    auto remainUs = deadlineUs - av_gettime_relative();
    cv.wait_for(lk, std::chrono::microseconds(remainUs));  // 每轮重算剩余量
}
// 醒来校验：av_gettime_relative() >= deadlineUs 才渲染，abort 则退出
```

`wait_for` 看似"相对超时"，但**每轮都重算剩余量**，等价于绝对 deadline 语义（§2.2），不会像裸 `sleep(delta)` 那样累积漂移；取消用 `cv.notify_all()`（flush / seek / pause 调用，§2.3）。

**选型速查**：

| 情况 | 选什么 |
|---|---|
| 播放器主体 C++ | `std::condition_variable` + `av_gettime_relative()` 当时基（零依赖） |
| 纯 C 项目 | GLib `g_cond_wait_until`（单调、跨平台）或薄封装 `pthread_cond_timedwait` + Win32 WaitableTimer |
| 要等 fd + 时间（网络流/IPC） | GLib `g_poll` / libuv，别用纯 cond |
| 高刷 / VR µs 对齐 | 上述只是阻塞原语，还需 §2.6 尾段自旋或 vsync 路径 |

> 关键不变：**时钟源统一、绝对 deadline、可取消、醒来校验、late 丢帧**——换哪个库，§2 的纪律都省不掉。

---

## 9. 现成开源方案选型

§8 讲的是「自己写」。动手前先看有没有现成的轮子——按「已在用的框架 / 通用跨平台库 / 只借鉴设计」三类选，能省掉大量平台适配工作。

### 9.1 已在用的多媒体框架（最优先）

若项目已依赖某个框架，直接用它的等待机制，别自己造：

| 框架 | 现成机制 | 说明 |
|---|---|---|
| **GStreamer** | `gst_clock_id_wait()` / `gst_clock_id_unschedule()` | 公开 API，绝对 ClockID + 可取消 + jitter 反馈，最贴合本文需求（§6.6） |
| **VLC** | `vlc_cond_timedwait()` + `vlc_clock` | **内部 API**，只有写 VLC 的 vout/aout 模块时可用，不能当通用库 link（§5.5） |
| **SDL / FFplay** | `SDL_CondWaitTimeout()` | 相对超时、单位 ms，精度有限，够一般点播；逐帧 PTS 对齐不推荐 |

### 9.2 通用跨平台库（自研时可直接用）

| 库 | 等待接口 | 时钟语义 | 特点 / 坑 |
|---|---|---|---|
| **C++ 标准库（首选）** | `std::condition_variable::wait_until(lock, steady_clock::tp)` + 循环校验 | `steady_clock` 单调 | 零依赖、跨平台一致性最好；libc++/libstdc++/MSVC 已处理各平台 timespec 差异（含 Darwin 的 REALTIME 陷阱） |
| **GLib** | `g_cond_wait_until(GCond*, GMutex*, gint64 end_time)` | `g_get_monotonic_time()` 绝对微秒，天然单调 | 跨平台（Win/iOS/Android/Linux），取消用 `g_cond_broadcast()`；GStreamer 底层就用它。适合已引入 GLib 的项目 |
| **libuv** | `uv_cond_timedwait(uv_cond_t*, uv_mutex_t*, uint64_t timeout_ns)` | 单调纳秒 | 轻量（Node.js 底层），Windows 有自有实现；**是相对超时**，需自己包绝对 deadline + 循环（§2.4） |
| **Boost.Thread** | `condition_variable::wait_until` | 同 std | 老项目可用，用法与 std 一致 |
| **Chromium base** | `base::ConditionVariable::TimedWait` | 单调 | 工程级实现，但依赖整个 base 库，一般只读代码借鉴 |

### 9.3 只借鉴设计的开源工程

想看「大厂怎么写」时读这些源码：

- **Chromium** `base/synchronization/condition_variable.{h,cc}` — 跨平台条件变量封装的教科书。
- **VLC** `src/*/thread.c` — Darwin 下 cond_timedwait 如何转成 timespec / ulock（§5.3）。
- **GStreamer** `gst/gstclock.c`、`gst/gstpoll.c` — ClockID 语义 + fd/时间混合等待（§6.2/§6.4）。
- **FFmpeg / ffplay** — SDL 等待的最小用法（但精度一般）。

### 9.4 选型决策

| 你的情况 | 选什么 |
|---|---|
| 什么框架都没用 | **C++ 标准库**——零依赖、跨平台一致性最好 |
| 要 fd + 时间混合等（网络流 / IPC） | **GLib** 或 **GStreamer GstClock** |
| 已在用 GStreamer | 直接用 `GstClock`，别自己造 |
| 高刷 / VR 要 µs 对齐 | 上述库都只是阻塞原语，还需加 §2.6 尾段自旋或 vsync 路径 |

> ⚠️ **一个贯穿全节的提醒**：很多库暴露的是「相对超时」接口（SDL、部分 `*_timedwait` 封装）。无论选哪个，都要在外面包一层「**绝对 deadline + 醒来校验**」循环——这正是 §2.2 / §2.4 的核心。库替你解决的是「如何挂起」，不是「如何不漂」。

---

## 附：常见误区清单

- ❌ `while(now<pts) usleep(1)` / `Sleep(1)` 轮询 → 烧核费电、PTS 漂移、不可取消（§1）
- ❌ 用 `CFAbsoluteTimeGetCurrent()` / `gettimeofday` 墙钟做 PTS 基准 → 被 NTP 调整跳变（§2.1）
- ❌ 相对 sleep 累积误差 → 改用绝对 deadline（§2.2）
- ❌ late 了还补睡追赶 → 雪崩式丢帧（§2.5）
- ❌ 全程自旋等 vsync → 只用尾段自旋 + yield（§2.6）
- ❌ 后台/熄屏仍高频音频 TimeGet → 功耗与抖动（学 VLC 关 TimeGet，§5.4）
- ❌ 误以为 VLC/GST 直接调 `mach_wait_until` → 它们都用可取消的 cond/poll 封装（§0、§5、§6）
- ❌ 在模拟器/WSL 上判定时钟精度 → 与真机偏差大，以真机为准
