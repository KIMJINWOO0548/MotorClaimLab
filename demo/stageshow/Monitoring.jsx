import { createRoot } from "react-dom/client";
import { Roll } from "stageshow/motion/Roll";
import { Stage } from "stageshow/stage";
import dashboard from "../../docs/index.html";
import "./monitoring.css";

// Read only the public, script-free summary. Never bundle a run directory.
const doc = new DOMParser().parseFromString(dashboard, "text/html");
const costs = [...doc.querySelectorAll(".chart .primary .point")].map(
	(point) => point.textContent,
);
const periods = [...doc.querySelectorAll("#trend tbody tr")].map((row, i) => ({
	label: row.querySelector(".flag").textContent,
	dates: row.querySelector("th small").textContent,
	cost: row.cells[1].textContent,
	difference: row.cells[2].lastChild.textContent,
	interval: row.cells[4].lastChild.lastChild.textContent,
	clear: [
		...doc.querySelectorAll(`#drift .p${i + 1} tbody td:last-child`),
	].filter((cell) => cell.textContent === "이내").length,
}));
const reasons = [
	"비용 차이의 95% 구간에 0이 포함됩니다.",
	"비용이 100 이상 늘고 구간 하한도 0보다 큽니다.",
	"두 기간 연속 성능이 저하됐습니다. 기존 모델은 그대로 유지합니다.",
];

if (
	costs.length !== 4 ||
	periods.length !== 3 ||
	periods.some((p, i) => p.cost !== costs[i + 1] || p.clear !== 10) ||
	!doc.querySelector(".sample")?.textContent.includes("합성") ||
	doc.querySelector("script, a:not([href^='#'])")
)
	throw new Error("Review the synthetic dashboard before filming this story.");

const aim = (i) => ({ at: `period-${i}`, x: 0.77, y: 0.55 });
async function walkthrough(a) {
	// Let the compact layout and digit widths settle before the first recorded frame.
	await a.wait(750);
	a.mark("overview");
	await a.wait(1200);
	for (const i of [0, 1, 2]) {
		await a.move(aim(i), { duration: i === 0 ? 650 : 480 });
		await a.click();
		await a.set({ period: i });
		a.mark(`window-${i + 1}`);
		await a.wait(i === 2 ? 3200 : 2450);
	}
	a.mark("end");
	await a.wait(300);
}

const points = costs.map((v, i) => [
	(i * 100) / 3,
	100 - Number(v.replaceAll(",", "")) / 50,
]);
const path = points.map(([x, y]) => `${x},${y}`).join(" ");
function Trend({ period }) {
	return (
		<div className="trend">
			<svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
				<defs>
					<linearGradient id="area" x1="0" x2="0" y1="0" y2="1">
						<stop stopColor="#46eaca" stopOpacity=".35" />
						<stop offset="1" stopColor="#46eaca" stopOpacity="0" />
					</linearGradient>
				</defs>
				<path
					d="M0 0H100 M0 50H100 M0 100H100"
					stroke="#36576a"
					vectorEffect="non-scaling-stroke"
				/>
				<polygon points={`0,100 ${path} 100,100`} fill="url(#area)" />
				<polyline
					points={path}
					fill="none"
					stroke="#69edcf"
					strokeWidth="3.5"
					strokeLinejoin="round"
					vectorEffect="non-scaling-stroke"
				/>
			</svg>
			{["5,000", "2,500", "0"].map((v, i) => (
				<span key={v} className="axis" style={{ top: `${50 * i}%` }}>
					{v}
				</span>
			))}
			{points.map(([left, top], i) => (
				<div className="point" key={left} style={{ left: `${left}%` }}>
					<span style={{ top: `${top}%` }}>{costs[i]}</span>
					<b>{i ? `${i}차` : "기준"}</b>
				</div>
			))}
			{points.map(([left, top], i) => (
				<i
					key={left}
					className="marker"
					style={{
						left: `${left}%`,
						top: `${top}%`,
						opacity: period + 1 === i ? 1 : 0,
					}}
				/>
			))}
		</div>
	);
}

function Monitoring() {
	return (
		<Stage
			width={1024}
			height={576}
			compact={{ below: 640, width: 358, height: 590 }}
			initial={{ period: 2 }}
			poster={{ period: 2 }}
			script={walkthrough}
			cursor={{ at: aim(2), idle: 950, ripple: true }}
			className="monitor"
			fidelity="realistic"
		>
			{({ period }, _rect, layout) => {
				const active = periods[period];
				return (
					<div className={`review ${layout}`}>
						<div className="mast">
							<div className="brand">
								<svg aria-hidden="true" viewBox="0 0 36 36">
									<path
										fill="#69edcf"
										d="M0 30 9 6h6l3 11 7-11h6l5 24h-7l-3-14-10 15-5-14-5 13Z"
									/>
								</svg>
								MotorClaimLab
							</div>
							<span>고액 청구 모니터링</span>
							<small>합성 데이터</small>
						</div>
						<div className="graph">
							<div className="unit">청구 1,000건당 가정 비용</div>
							<div className="amount" key={layout}>
								<strong>
									<Roll stagger={25}>{active.cost}</Roll>
								</strong>
								<span className="delta">
									기준 대비 <Roll variant="fade">{active.difference}</Roll>
								</span>
							</div>
							<Trend period={period} />
						</div>
						<div className="reading">
							<div className="periods">
								<div
									className="thumb"
									style={{ transform: `translateX(${period * 100}%)` }}
								/>
								{periods.map((p, i) => (
									<span
										key={p.dates}
										className={period === i ? "chosen" : ""}
										data-target={`period-${i}`}
										data-cursor="pointer"
									>
										{i + 1}차
									</span>
								))}
							</div>
							<div className="details">
								{periods.map((p, i) => (
									<div
										key={p.dates}
										className={`result r${i}`}
										aria-hidden={i !== period}
									>
										<div className="when">{p.dates}</div>
										<h2>{p.label}</h2>
										<p>{reasons[i]}</p>
										<div className="bounds">
											비용 차이의 95% 구간<strong>{p.interval}</strong>
										</div>
										<div className="signals">
											<span>입력 9개와 모델 점수</span>
											<b>분포 경보 없음</b>
										</div>
									</div>
								))}
							</div>
						</div>
					</div>
				);
			}}
		</Stage>
	);
}
createRoot(document.getElementById("demo")).render(<Monitoring />);
