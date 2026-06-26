# AGENTS.md

MicroPython 热重载框架:host 端 Python CLI(`mpyhr`)+ device 端 MicroPython 运行时。改本地 `.py` → 串口帧协议推送到板子 → 在永不重启的 asyncio loop 内局部热重载,硬件外设与应用状态不丢失。

## 两套独立的包(关键)

- `host/mpyhr/` — 在 **CPython** 上运行(PC 端 CLI)。可用全部 CPython 特性 + pyserial/mpremote/watchdog。
- `device/mpyhr/` — 部署到板子,在 **MicroPython** 上运行。**不可** import host 代码,**不可**用 MicroPython 没有的 CPython 特性。
- `host/mpyhr/protocol.py` 与 `device/mpyhr/protocol.py` 是**镜像**:帧格式必须**字节级兼容**。改一个必须同步改另一个,`test_protocol.py` 会验证两者编码一致。

## 命令

- 跑全部测试:`uv run pytest`(host 协议测试用纯 CPython;device 测试自动在 unix-port micropython 子进程上跑)。
- 装依赖:`uv sync`。
- device 文件语法检查:`/mnt/dev-cold/micropython/mpy-cross/build/mpy-cross <file>.py`。

## 测试环境

- device 端测试依赖 unix-port micropython 二进制,默认路径 `/mnt/dev-cold/micropython/ports/unix/build-standard/micropython`,用环境变量 `MPYHR_MICROPYTHON` 覆盖。二进制不存在时这些测试会 skip(纯 CPython 测试仍跑)。
- `tests/device_unit_mpy.py` 在 MicroPython 下运行,用自带的 `check()` 断言(不是 pytest);由 `tests/test_device_unit.py` 作为子进程调起。新增 device 单测加到前者,函数名以 `test_` 开头即自动发现。

## 设计铁律(改 device 运行时前必读)

1. **跨 reload 存活的只能是 `registry.state` 里的数据**;协程执行位置一律视为可丢弃,不续传断点。
2. **reload 只在边界发生**(supervisor 在 app loop 顶部检查 `reload_pending`),绝不打断进行中的操作;`reg.reload_locked` 为真(事务中)时推迟。
3. **硬件由 `registry.resources` 持有**,构造一次,重载模块通过 `setup(resources, state)` 复用,绝不重建。
4. 中间态危险五级(L1 帧/总线、L2 链式增量、L3 连接、L4 需注销回调、L5 持久半写)对应机制:reload gate / `reg.transaction()` / `reg.disposer`(L4 防崩溃地基)/ `reg.atomic_write`+`recover()`。完整设计见仓库根的设计计划文档。

## 用户 app 契约

```python
def setup(resources, state): ...      # 每次(重)载一次:幂等建硬件、初始化 state、注册 disposer
async def render(resources, state): ...  # 一个安全工作单元(一帧/一事务),持久数据进 state
```

## 提交规范

约定式提交(Conventional Commits)+ **中文描述**。例:`feat: 新增帧协议重同步自愈`、`fix: 修正 reload 边界判断`。
