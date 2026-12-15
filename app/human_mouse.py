"""拟人鼠标：状态化光标 + 贝塞尔轨迹 + 非对称速度 + 低频抖动。

原来的写法是三段 `page.mouse.move(..., steps=N)`：Playwright 会在同一瞬间把
N 个点连着发出去，于是浏览器看到的是“鼠标凭空出现 → 三条直线 → 立刻按下”，
这比任何轨迹算法本身都好识别。这里换成真按时间推进的移动：

- 光标位置跨多次点击保留，不会再从固定偏移瞬移回来；
- 路径用三次贝塞尔，控制点带法向随机偏移，不会退化成直线；
- 速度用最小加加速度曲线的偏斜版本，加速段短、减速段长；
- 抖动是 1~3Hz 的低频正弦漂移，而不是每帧独立的白噪声；
- 少量概率出现过冲再回修、中途停顿，按距离采样、坐标取整。

只依赖标准库 + 一个 ``page`` 的 ``mouse``；不 import Playwright，纯逻辑可单测。
"""
from __future__ import annotations

import asyncio
import math
import random

# 采样密度：每 3~4 像素一个点，点太少会显得“滑”，点太多只是浪费 CPU。
PIXELS_PER_SAMPLE = 3.4
MAX_SAMPLES = 72
MIN_SAMPLES = 16


def _clamp(value, low, high):
    return low if value < low else (high if value > high else value)


def _min_jerk(u):
    """最小加加速度位移曲线：两端速度为 0，中段最快。"""
    return u * u * u * (10 - 15 * u + 6 * u * u)


def _bezier(p0, p1, p2, p3, t):
    mt = 1 - t
    a = mt * mt * mt
    b = 3 * mt * mt * t
    c = 3 * mt * t * t
    d = t * t * t
    return (a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0],
            a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1])


def build_path(start, target, rng=None, viewport=None):
    """生成一串 (x, y, dt)，坐标已取整，dt 为秒。

    viewport 给 (宽, 高) 时会把点夹在可视区域内，避免点到滚动条外侧。
    """
    rng = rng or random
    sx, sy = float(start[0]), float(start[1])
    tx, ty = float(target[0]), float(target[1])
    dx, dy = tx - sx, ty - sy
    dist = math.hypot(dx, dy)
    if dist < 2:
        return [{"x": int(round(tx)), "y": int(round(ty)), "dt": rng.uniform(0.02, 0.05)}]

    # 控制点：沿路径 20~36% 与 62~86% 处，再沿法线随机甩开一点，弯度有但不过分。
    nx, ny = (-dy / dist, dx / dist) if dist else (0.0, 0.0)
    off1 = rng.uniform(-0.16, 0.16) * dist
    off2 = rng.uniform(-0.16, 0.16) * dist
    c1 = (sx + dx * rng.uniform(0.18, 0.36) + nx * off1,
          sy + dy * rng.uniform(0.18, 0.36) + ny * off1)
    c2 = (sx + dx * rng.uniform(0.62, 0.86) + nx * off2,
          sy + dy * rng.uniform(0.62, 0.86) + ny * off2)

    samples = int(_clamp(dist / PIXELS_PER_SAMPLE + rng.uniform(-2, 3),
                         MIN_SAMPLES, MAX_SAMPLES))
    duration = _clamp(0.34 + dist / 820.0 + rng.uniform(-0.05, 0.12), 0.34, 1.55)

    # 低频抖动：正弦慢漂，肉眼是“手有点抖”，频谱上是低频，不是白噪声。
    tremor_amp = rng.uniform(0.2, 0.8)
    tremor_freq = rng.uniform(1.0, 3.2)
    tremor_phase = rng.uniform(0, 2 * math.pi)
    # 加速段短一点：对进度参数做轻微前置压缩，减速尾巴自然变长。
    skew = rng.uniform(0.82, 0.94)

    # 过冲：真人手快到时容易冲过去几像素再回来，这里给 8% 概率。
    overshoot = dist > 60 and rng.random() < 0.08
    over_len = rng.uniform(2.0, 5.0) if overshoot else 0.0

    end = (tx + (dx / dist) * over_len, ty + (dy / dist) * over_len) if dist else (tx, ty)
    p3 = (end[0], end[1])
    p1 = (c1[0], c1[1])
    p2 = (c2[0], c2[1])

    points = []
    pause_at = rng.uniform(0.35, 0.7) if rng.random() < 0.06 else -1
    base_dt = duration / samples
    for index in range(1, samples + 1):
        raw = index / samples
        t = raw ** skew
        px, py = _bezier((sx, sy), p1, p2, p3, t)
        wobble = tremor_amp * math.sin(2 * math.pi * tremor_freq * t + tremor_phase)
        px += nx * wobble + rng.uniform(-0.15, 0.15)
        py += ny * wobble + rng.uniform(-0.15, 0.15)
        if viewport:
            px = _clamp(px, 1, max(2, viewport[0] - 2))
            py = _clamp(py, 1, max(2, viewport[1] - 2))
        dt = base_dt * rng.uniform(0.72, 1.32)
        if pause_at >= 0 and raw >= pause_at and not any(p.get("pause") for p in points):
            dt += rng.uniform(0.06, 0.18)
            points.append({"x": int(round(px)), "y": int(round(py)), "dt": dt, "pause": True})
            continue
        points.append({"x": int(round(px)), "y": int(round(py)), "dt": dt})

    if overshoot:
        # 回修：3~5 个小步退回真正的落点。
        back = int(rng.uniform(3, 5))
        cur = end
        for index in range(1, back + 1):
            ratio = index / back
            px = cur[0] + (tx - cur[0]) * ratio
            py = cur[1] + (ty - cur[1]) * ratio
            if viewport:
                px = _clamp(px, 1, max(2, viewport[0] - 2))
                py = _clamp(py, 1, max(2, viewport[1] - 2))
            points.append({"x": int(round(px)), "y": int(round(py)),
                           "dt": rng.uniform(0.014, 0.034)})
    points.append({"x": int(round(tx)), "y": int(round(ty)),
                   "dt": rng.uniform(0.008, 0.02)})
    return points


class Cursor:
    """跨多次点击记住光标位置，避免每次都从固定偏移“瞬移”回来。"""

    def __init__(self, rng=None):
        self.rng = rng or random.Random()
        self.x = None
        self.y = None

    def reset(self, viewport=None):
        """新一次签到重新起手：真人在一个位置上放鼠标，不会从 (0,0) 出发。"""
        width, height = viewport or (1366, 900)
        self.x = self.rng.uniform(width * 0.08, width * 0.36)
        self.y = self.rng.uniform(height * 0.22, height * 0.62)
        return self

    def seed_if_unknown(self, viewport=None):
        if self.x is None or self.y is None:
            self.reset(viewport)

    async def move_to(self, page, x, y, viewport=None, pause=True):
        """走到目标点；返回本段的点数和耗时（秒），用于日志与诊断。"""
        self.seed_if_unknown(viewport)
        points = build_path((self.x, self.y), (x, y), rng=self.rng, viewport=viewport)
        started = _now()
        for point in points:
            await page.mouse.move(point["x"], point["y"])
            await asyncio.sleep(point["dt"])
        self.x, self.y = points[-1]["x"], points[-1]["y"]
        if pause:
            await asyncio.sleep(self.rng.uniform(0.02, 0.08))
        return {"points": len(points), "seconds": round(_now() - started, 3)}

    async def click(self, page, x, y, viewport=None):
        """走位 → 悬停微调 → 按下（带微漂移）→ 松开 → 移开。

        返回结构化记录，供诊断导出时还原“这一下是怎么点的”。
        """
        record = {"x": int(round(x)), "y": int(round(y))}
        record["approach"] = await self.move_to(page, x, y, viewport=viewport)
        # 悬停：真人到点后常有一下微调再按。
        settle = self.rng.uniform(0.2, 0.55)
        await asyncio.sleep(settle)
        record["settle_move"] = None
        if self.rng.random() < 0.7:
            jitter = (x + self.rng.uniform(-2.0, 2.0), y + self.rng.uniform(-1.5, 1.5))
            record["settle_move"] = await self.move_to(page, jitter[0], jitter[1],
                                                       viewport=viewport, pause=False)
            await asyncio.sleep(self.rng.uniform(0.04, 0.12))
        await page.mouse.move(int(round(x)), int(round(y)))
        await page.mouse.down()
        press_ms = int(self.rng.uniform(65, 135))
        drift = self.rng.random() < 0.5
        if drift:
            await asyncio.sleep(press_ms / 2000.0)
            await page.mouse.move(int(round(x + self.rng.uniform(-1, 1))),
                                  int(round(y + self.rng.uniform(-1, 1))))
            await asyncio.sleep(press_ms / 2000.0)
        else:
            await asyncio.sleep(press_ms / 1000.0)
        await page.mouse.up()
        record["press_ms"] = press_ms
        record["settle"] = round(settle, 3)
        # 点完手会自然移开一点；一直钉在勾选框上反而不像人。
        away = (x + self.rng.choice([-1, 1]) * self.rng.uniform(4, 12),
                y + self.rng.uniform(3, 11))
        record["leave"] = await self.move_to(page, away[0], away[1], viewport=viewport,
                                             pause=False)
        return record


def _now():
    import time
    return time.monotonic()