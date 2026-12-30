import React, { useEffect, useRef, useState } from "react";

type Difficulty = "medium" | "hard";

interface WindVec {
  x: number;
  y: number;
}

interface FlyingArrow {
  progress: number;
  landX: number;
  landY: number;
  owner: "you" | "pixel";
}

interface StuckArrow {
  x: number;
  y: number;
  owner: "you" | "pixel";
}

const W = 640;
const H = 370;
const HORIZON_Y = 128;
const TARGET_X = W / 2;
const TARGET_Y = 166;
const MAX_ROUNDS = 5;

function randomWind(diff: Difficulty): WindVec {
  const max = diff === "hard" ? 6.5 : 4.0;
  const rx = (Math.random() * 2 - 1) * max;
  const ry = diff === "hard" ? (Math.random() * 2 - 1) * 2.5 : 0;
  return { x: Math.round(rx * 10) / 10, y: Math.round(ry * 10) / 10 };
}

function scoreHit(dx: number, dy: number, radius: number): { pts: number; label: string } {
  const d = Math.hypot(dx, dy);
  if (d <= radius * 0.18) return { pts: 10, label: "Bullseye +10" };
  if (d <= radius * 0.38) return { pts: 8, label: "Inner +8" };
  if (d <= radius * 0.6) return { pts: 6, label: "Blue +6" };
  if (d <= radius * 0.82) return { pts: 4, label: "Outer +4" };
  if (d <= radius) return { pts: 2, label: "Edge +2" };
  return { pts: 0, label: "Missed" };
}

function solveBotAim(wind: WindVec, diff: Difficulty, radius: number): { x: number; y: number } {
  const windShift = diff === "hard" ? 6.8 : 5.6;
  const spread = diff === "hard" ? radius * 0.24 : radius * 0.58;
  const angle = Math.random() * Math.PI * 2;
  const dist = Math.random() * spread;
  return {
    x: TARGET_X - wind.x * windShift + Math.cos(angle) * dist,
    y: TARGET_Y - wind.y * windShift + Math.sin(angle) * dist,
  };
}

function drawNockedArrow(
  ctx: CanvasRenderingContext2D,
  bx: number,
  by: number,
  aimX: number,
  aimY: number,
  pullBack: number,
) {
  const dx = aimX - bx;
  const dy = aimY - by;
  const len = Math.max(1, Math.hypot(dx, dy));
  const ux = dx / len;
  const uy = dy / len;
  const nx = -uy;
  const ny = ux;

  const tailX = bx - ux * (22 + pullBack);
  const tailY = by - uy * (22 + pullBack);
  const tipX = bx + ux * (68 - pullBack * 0.4);
  const tipY = by + uy * (68 - pullBack * 0.4);

  // Shaft
  ctx.strokeStyle = "#5C3A21";
  ctx.lineWidth = 4;
  ctx.lineCap = "round";
  ctx.beginPath();
  ctx.moveTo(tailX, tailY);
  ctx.lineTo(tipX, tipY);
  ctx.stroke();

  // Fletching feathers (vibrant orange-red)
  ctx.fillStyle = "#9ef09a";
  for (const side of [-1, 1]) {
    ctx.beginPath();
    ctx.moveTo(tailX + ux * 16, tailY + uy * 16);
    ctx.lineTo(tailX + ux * 4 + nx * side * 9, tailY + uy * 4 + ny * side * 9);
    ctx.lineTo(tailX - ux * 2 + nx * side * 6, tailY - uy * 2 + ny * side * 6);
    ctx.closePath();
    ctx.fill();
  }

  // Broadhead tip
  ctx.fillStyle = "#ececef";
  ctx.beginPath();
  ctx.moveTo(tipX + ux * 10, tipY + uy * 10);
  ctx.lineTo(tipX + nx * 4, tipY + ny * 4);
  ctx.lineTo(tipX - nx * 4, tipY - ny * 4);
  ctx.closePath();
  ctx.fill();
}

export function ArcheryGame({ onBack }: { onBack: () => void }) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [difficulty, setDifficulty] = useState<Difficulty | null>(null);
  const [round, setRound] = useState(1);
  const [turn, setTurn] = useState<"you" | "pixel" | "over">("you");
  const [wind, setWind] = useState<WindVec>(() => randomWind("medium"));
  const [scores, setScores] = useState<{ you: number; pixel: number }>({ you: 0, pixel: 0 });
  const [lastShot, setLastShot] = useState("Hold and drag on the range to aim & shoot");
  const [stuck, setStuck] = useState<StuckArrow[]>([]);

  const aimRef = useRef<{ active: boolean; x: number; y: number }>({
    active: false,
    x: TARGET_X,
    y: TARGET_Y,
  });
  const arrowRef = useRef<FlyingArrow | null>(null);
  const stateRef = useRef({ difficulty, round, turn, wind, stuck });
  stateRef.current = { difficulty, round, turn, wind, stuck };

  const windShift = difficulty === "hard" ? 6.8 : 5.6;

  function startMode(diff: Difficulty) {
    arrowRef.current = null;
    aimRef.current = { active: false, x: TARGET_X, y: TARGET_Y };
    setDifficulty(diff);
    setRound(1);
    setTurn("you");
    setWind(randomWind(diff));
    setScores({ you: 0, pixel: 0 });
    setStuck([]);
    setLastShot("Hold and drag on the range to aim & shoot");
  }

  useEffect(() => {
    if (!difficulty || turn !== "pixel") return;
    const timer = setTimeout(() => {
      if (arrowRef.current) return;
      const { wind: w, difficulty: d } = stateRef.current;
      if (!d) return;
      const tr = d === "hard" ? 42 : 52;
      const ws = d === "hard" ? 6.8 : 5.6;
      const aim = solveBotAim(w, d, tr);
      arrowRef.current = {
        progress: 0,
        landX: aim.x + w.x * ws,
        landY: aim.y + w.y * ws + 4,
        owner: "pixel",
      };
      setLastShot("Pixel is shooting...");
    }, 650);
    return () => clearTimeout(timer);
  }, [difficulty, turn]);

  useEffect(() => {
    if (!difficulty) return;
    let raf = 0;
    let lastTs = performance.now();

    const frame = (now: number) => {
      const dt = Math.min(0.032, (now - lastTs) / 1000);
      lastTs = now;
      const cur = stateRef.current;
      const tr = cur.difficulty === "hard" ? 42 : 52;

      const arr = arrowRef.current;
      if (arr) {
        arr.progress += dt * 2.2;
        if (arr.progress >= 1) {
          const { pts, label } = scoreHit(arr.landX - TARGET_X, arr.landY - TARGET_Y, tr);
          const landed: StuckArrow = { x: arr.landX, y: arr.landY, owner: arr.owner };
          arrowRef.current = null;
          setStuck((prev) => [...prev.slice(-7), landed]);

          if (arr.owner === "you") {
            setScores((s) => ({ ...s, you: s.you + pts }));
            setLastShot(`${label} — Pixel's turn...`);
            setTurn("pixel");
          } else {
            setScores((s) => ({ ...s, pixel: s.pixel + pts }));
            if (cur.round >= MAX_ROUNDS) {
              setLastShot(`Pixel: ${label} Match complete.`);
              setTurn("over");
            } else {
              setLastShot(`Pixel: ${label} Your turn.`);
              setRound((r) => r + 1);
              if (cur.difficulty) setWind(randomWind(cur.difficulty));
              setTurn("you");
            }
          }
        }
      }

      const canvas = canvasRef.current;
      const ctx = canvas?.getContext("2d");
      if (ctx) {
        // Sky gradient + soft clouds
        const sky = ctx.createLinearGradient(0, 0, 0, HORIZON_Y);
        sky.addColorStop(0, "#56CCF2");
        sky.addColorStop(1, "#E0F4FF");
        ctx.fillStyle = sky;
        ctx.fillRect(0, 0, W, HORIZON_Y);

        ctx.fillStyle = "rgba(255,255,255,0.72)";
        for (const [cx, cy, cr] of [
          [110, 42, 22],
          [134, 46, 16],
          [490, 36, 20],
          [514, 40, 15],
        ]) {
          ctx.beginPath();
          ctx.arc(cx, cy, cr, 0, Math.PI * 2);
          ctx.fill();
        }

        // Lush layered trees along horizon
        for (let tx = -12; tx < W + 24; tx += 34) {
          ctx.fillStyle = tx % 68 === 0 ? "#4D7C2B" : "#659B38";
          ctx.beginPath();
          ctx.arc(tx, HORIZON_Y, 24, Math.PI, 0);
          ctx.fill();
        }

        // Striped grass turf
        const grass = ctx.createLinearGradient(0, HORIZON_Y, 0, H);
        grass.addColorStop(0, "#76B83F");
        grass.addColorStop(1, "#4E8F27");
        ctx.fillStyle = grass;
        ctx.fillRect(0, HORIZON_Y, W, H - HORIZON_Y);

        // Perspective lane lines
        ctx.strokeStyle = "rgba(255,255,255,0.75)";
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(TARGET_X, HORIZON_Y);
        ctx.lineTo(TARGET_X, H);
        ctx.moveTo(TARGET_X - 60, HORIZON_Y);
        ctx.lineTo(44, H);
        ctx.moveTo(TARGET_X + 60, HORIZON_Y);
        ctx.lineTo(W - 44, H);
        ctx.stroke();

        // Wooden side fences with posts
        ctx.strokeStyle = "#6B4423";
        ctx.lineWidth = 5;
        ctx.beginPath();
        ctx.moveTo(TARGET_X - 115, HORIZON_Y + 4);
        ctx.lineTo(0, H - 62);
        ctx.moveTo(TARGET_X + 115, HORIZON_Y + 4);
        ctx.lineTo(W, H - 62);
        ctx.stroke();

        for (let i = 0; i < 4; i++) {
          const p = (i + 1) / 4;
          const lx = TARGET_X - 115 - p * (TARGET_X - 115);
          const rx = TARGET_X + 115 + p * (W - TARGET_X - 115);
          const py = HORIZON_Y + 4 + p * (H - 62 - HORIZON_Y - 4);
          ctx.fillStyle = "#533217";
          ctx.fillRect(lx - 3, py - 18, 6, 22);
          ctx.fillRect(rx - 3, py - 18, 6, 22);
        }

        // Distance markers
        for (const [label, yPos, spread] of [
          ["70", 198, 86],
          ["50", 236, 128],
          ["30", 288, 186],
        ] as const) {
          for (const side of [-1, 1]) {
            const mx = TARGET_X + side * spread;
            ctx.fillStyle = "#111113";
            ctx.fillRect(mx - 15, yPos - 10, 30, 18);
            ctx.strokeStyle = "#9ef09a";
            ctx.lineWidth = 1.2;
            ctx.strokeRect(mx - 15, yPos - 10, 30, 18);
            ctx.fillStyle = "#ececef";
            ctx.font = "bold 11px sans-serif";
            ctx.textAlign = "center";
            ctx.fillText(label, mx, yPos + 3);
          }
        }

        // Target A-frame stand
        ctx.strokeStyle = "#7C4A21";
        ctx.lineWidth = 6;
        ctx.beginPath();
        ctx.moveTo(TARGET_X, TARGET_Y);
        ctx.lineTo(TARGET_X - 38, TARGET_Y + tr + 28);
        ctx.moveTo(TARGET_X, TARGET_Y);
        ctx.lineTo(TARGET_X + 38, TARGET_Y + tr + 28);
        ctx.stroke();

        // Target rings
        const rings: Array<[number, string]> = [
          [tr, "#FFFFFF"],
          [tr * 0.82, "#141414"],
          [tr * 0.6, "#2563EB"],
          [tr * 0.38, "#D93B1F"],
          [tr * 0.18, "#F5B742"],
        ];
        for (const [rad, col] of rings) {
          ctx.fillStyle = col;
          ctx.beginPath();
          ctx.arc(TARGET_X, TARGET_Y, rad, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.strokeStyle = "#141414";
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.arc(TARGET_X, TARGET_Y, tr, 0, Math.PI * 2);
        ctx.stroke();

        // Wind streaks
        ctx.strokeStyle = "rgba(255,255,255,0.5)";
        ctx.lineWidth = 1.5;
        for (let i = 0; i < 6; i++) {
          const sx = (((i * 115 + now * 0.06 * cur.wind.x) % W) + W) % W;
          const sy = (((60 + i * 44 + now * 0.04 * cur.wind.y) % H) + H) % H;
          ctx.beginPath();
          ctx.moveTo(sx, sy);
          ctx.lineTo(sx + cur.wind.x * 5, sy + cur.wind.y * 5);
          ctx.stroke();
        }

        // Stuck arrows (straight-on fletching fins + nock centered on impact point)
        for (const s of cur.stuck) {
          const finColor = s.owner === "you" ? "#9ef09a" : "#7dd3fc";
          ctx.strokeStyle = finColor;
          ctx.lineWidth = 2;
          for (const a of [-Math.PI / 2, Math.PI / 6, (5 * Math.PI) / 6]) {
            ctx.beginPath();
            ctx.moveTo(s.x, s.y);
            ctx.lineTo(s.x + Math.cos(a) * 7, s.y + Math.sin(a) * 7);
            ctx.stroke();
          }
          ctx.fillStyle = "#141414";
          ctx.beginPath();
          ctx.arc(s.x, s.y, 2.6, 0, Math.PI * 2);
          ctx.fill();
        }

        // Flying arrow (from centered bottom bow into the target)
        if (arr) {
          const t = arr.progress;
          const startX = W / 2;
          const startY = H - 22;
          const curX = startX + (arr.landX - startX) * t;
          const curY = startY + (arr.landY - startY) * t - Math.sin(t * Math.PI) * 32;
          const tailScale = 1 - t * 0.65;
          const dx = curX - startX;
          const dy = curY - startY;
          const len = Math.max(1, Math.hypot(dx, dy));
          const tailX = curX - (dx / len) * 34 * tailScale;
          const tailY = curY - (dy / len) * 34 * tailScale;
          ctx.strokeStyle = "#4A2C16";
          ctx.lineWidth = 3 * tailScale + 1;
          ctx.beginPath();
          ctx.moveTo(tailX, tailY);
          ctx.lineTo(curX, curY);
          ctx.stroke();
          ctx.fillStyle = arr.owner === "you" ? "#9ef09a" : "#7dd3fc";
          ctx.beginPath();
          ctx.arc(tailX, tailY, 4 * tailScale + 1, 0, Math.PI * 2);
          ctx.fill();
          ctx.fillStyle = "#FFFFFF";
          ctx.beginPath();
          ctx.arc(curX, curY, 2.8 * tailScale + 1, 0, Math.PI * 2);
          ctx.fill();
        }

        // Sight reticle when aiming
        const swayX = aimRef.current.active
          ? Math.sin(now * 0.004) * (cur.difficulty === "hard" ? 6 : 2.5)
          : 0;
        const swayY = aimRef.current.active
          ? Math.cos(now * 0.0033) * (cur.difficulty === "hard" ? 5 : 2)
          : 0;
        const aimX = aimRef.current.x + swayX;
        const aimY = aimRef.current.y + swayY;

        if (aimRef.current.active) {
          ctx.strokeStyle = "#9ef09a";
          ctx.lineWidth = 2.2;
          ctx.beginPath();
          ctx.arc(aimX, aimY, 14, 0, Math.PI * 2);
          ctx.moveTo(aimX - 20, aimY);
          ctx.lineTo(aimX + 20, aimY);
          ctx.moveTo(aimX, aimY - 20);
          ctx.lineTo(aimX, aimY + 20);
          ctx.stroke();
        }

        // Centered first-person bow + nocked arrow
        const bx = W / 2;
        const by = H - 14;
        const bowTilt = aimRef.current.active ? (aimX - TARGET_X) * 0.0014 : 0;
        ctx.save();
        ctx.translate(bx, by);
        ctx.rotate(bowTilt);
        ctx.strokeStyle = "#141414";
        ctx.lineWidth = 9;
        ctx.beginPath();
        ctx.arc(0, 18, 68, -2.55, -0.59);
        ctx.stroke();
        ctx.strokeStyle = "#9ef09a";
        ctx.lineWidth = 4.5;
        ctx.beginPath();
        ctx.arc(0, 18, 68, -1.9, -1.24);
        ctx.stroke();
        ctx.restore();

        if (cur.turn === "you" && !arr) {
          drawNockedArrow(ctx, bx, by - 12, aimX, aimY, aimRef.current.active ? 10 : 0);
        }
      }

      raf = requestAnimationFrame(frame);
    };

    raf = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(raf);
  }, [difficulty]);

  function getPos(e: React.PointerEvent<HTMLCanvasElement>) {
    const rect = e.currentTarget.getBoundingClientRect();
    return {
      x: ((e.clientX - rect.left) / rect.width) * W,
      y: ((e.clientY - rect.top) / rect.height) * H,
    };
  }

  function handlePointerDown(e: React.PointerEvent<HTMLCanvasElement>) {
    if (turn !== "you" || arrowRef.current) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    const p = getPos(e);
    aimRef.current = { active: true, x: p.x, y: p.y };
  }

  function handlePointerMove(e: React.PointerEvent<HTMLCanvasElement>) {
    if (!aimRef.current.active) return;
    const p = getPos(e);
    aimRef.current.x = p.x;
    aimRef.current.y = p.y;
  }

  function handlePointerUp() {
    if (!aimRef.current.active || turn !== "you" || arrowRef.current) return;
    const { x, y } = aimRef.current;
    aimRef.current.active = false;
    arrowRef.current = {
      progress: 0,
      landX: x + wind.x * windShift,
      landY: y + wind.y * windShift + 4,
      owner: "you",
    };
    setLastShot("Arrow in flight...");
  }

  // Compact punchy mode buttons (no wordy paragraphs)
  if (difficulty === null) {
    return (
      <div className="game-panel archery-panel">
        <div className="game-nav">
          <button type="button" className="btn-secondary game-back" onClick={onBack}>
            ← All Games
          </button>
        </div>
        <div className="archery-pick-wrap">
          <div className="archery-pick-head">
            <h2 className="archery-pick-title">Archery 2D</h2>
            <p className="archery-pick-sub">Select bot difficulty</p>
          </div>
          <div className="archery-mode-btns">
            <button type="button" className="archery-mode-btn" onClick={() => startMode("medium")}>
              <div className="archery-mode-top">
                <span className="archery-mode-tag">Balanced</span>
                <span className="archery-mode-go">Play →</span>
              </div>
              <strong>Medium</strong>
              <span className="archery-mode-meta">4 m/s wind · Standard target</span>
            </button>
            <button type="button" className="archery-mode-btn" onClick={() => startMode("hard")}>
              <div className="archery-mode-top">
                <span className="archery-mode-tag hard">Challenge</span>
                <span className="archery-mode-go">Play →</span>
              </div>
              <strong>Hard</strong>
              <span className="archery-mode-meta">7 m/s 2D wind · Compact target</span>
            </button>
          </div>
        </div>
      </div>
    );
  }

  const windSpeed = Math.hypot(wind.x, wind.y).toFixed(1);
  const windDeg = Math.round((Math.atan2(wind.y, wind.x) * 180) / Math.PI);
  const statusText =
    turn === "over"
      ? scores.you > scores.pixel
        ? "You win"
        : scores.pixel > scores.you
          ? "Pixel wins"
          : "Draw"
      : turn === "you"
        ? `Round ${round}/${MAX_ROUNDS} · Your turn`
        : `Round ${round}/${MAX_ROUNDS} · Pixel's turn`;

  return (
    <div className="game-panel archery-panel">
      <div className="game-nav">
        <button type="button" className="btn-secondary game-back" onClick={onBack}>
          ← All Games
        </button>
        <span className="game-status-pill">{difficulty === "hard" ? "Hard" : "Medium"}</span>
        <button
          type="button"
          className={turn === "over" ? "btn-play-again" : ""}
          onClick={() => startMode(difficulty)}
        >
          {turn === "over" ? "Play Again" : "New Game"}
        </button>
      </div>

      <div className="game-head">
        <h2 className="game-title">Archery 2D</h2>
        <span
          className={`game-status-pill ${
            turn === "over" ? (scores.you > scores.pixel ? "win" : scores.pixel > scores.you ? "lose" : "") : ""
          }`}
        >
          {statusText}
        </span>
      </div>

      <div className="archery-hud">
        <span className="score-pill you">You · {scores.you}</span>
        <span className="wind-pill" title="Wind pushes your arrow in the arrow direction">
          <span className="wind-arrow" style={{ transform: `rotate(${windDeg}deg)` }} aria-hidden="true">
            →
          </span>
          <strong>{windSpeed} m/s</strong>
        </span>
        <span className="score-pill pixel">Pixel · {scores.pixel}</span>
      </div>

      <div className="game-stage">
        <canvas
          ref={canvasRef}
          width={W}
          height={H}
          className="archery-canvas"
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onPointerCancel={handlePointerUp}
        />
        {turn === "over" && (
          <div className="game-over-overlay" role="dialog" aria-label="Match result">
            <div className="game-over-card">
              <h3 className="game-over-title">
                {scores.you > scores.pixel ? "You win" : scores.pixel > scores.you ? "Pixel wins" : "Draw"}
              </h3>
              <p className="game-over-sub">
                You {scores.you} · Pixel {scores.pixel}
              </p>
              <div className="game-over-actions">
                <button type="button" className="btn-secondary" onClick={onBack}>
                  Back
                </button>
                <button type="button" className="btn-play-again" onClick={() => startMode(difficulty)}>
                  Play Again
                </button>
              </div>
            </div>
          </div>
        )}
      </div>

      <p className="archery-hint">{lastShot}</p>
    </div>
  );
}
