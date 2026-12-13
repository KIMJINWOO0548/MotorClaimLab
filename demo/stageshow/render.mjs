// Optional media tooling. Reuse an existing Stageshow checkout, never install on launch.
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = fileURLToPath(new URL("../../", import.meta.url));
const home = process.env.STAGESHOW_HOME;
const name = process.argv[2];
if (!home || !name || !/^[a-z0-9][a-z0-9_-]*$/i.test(name)) {
	throw new Error("Set STAGESHOW_HOME and provide a fresh run name.");
}
const tools = createRequire(resolve(home, "package.json"));
const { buildSync } = tools("esbuild");
const { chromium } = tools("playwright-core");
const out = join(root, "reports/runs", name);
mkdirSync(join(root, "reports/runs"), { recursive: true });
mkdirSync(out);
const preview = join(out, "index.html");
const { outputFiles } = buildSync({
	entryPoints: [join(root, "demo/stageshow/Monitoring.jsx")],
	outdir: out,
	write: false,
	alias: { stageshow: resolve(home, "kit") },
	nodePaths: [resolve(home, "node_modules")],
	loader: { ".html": "text" },
	jsx: "automatic",
	format: "esm",
	bundle: true,
	define: {
		"import.meta.env.DEV": "true",
		"process.env.NODE_ENV": '"production"',
	},
});
const source = (ext) => outputFiles.find((f) => f.path.endsWith(ext)).text;
writeFileSync(
	preview,
	`<!doctype html><html lang="ko"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>MotorClaimLab · 합성 청구 모니터링 시연</title>
<style>${source(".css")}</style><div id="demo"></div>
<script type="module">${source(".js").replaceAll("</script", "<\\/script")}</script></html>`,
);
console.log(pathToFileURL(preview).href);

if (process.argv.includes("--preview")) process.exit(0);

const fps = 24;
const clock = buildSync({
	entryPoints: [resolve(home, "kit/clock.ts")],
	bundle: true,
	write: false,
	format: "iife",
	globalName: "film",
}).outputFiles[0].text;
const browser = await chromium.launch({
	executablePath: process.env.CHROME_PATH,
});
const scenes = ["기준 충족", "성능 저하 검토", "재학습 요청"];

async function record(mobile) {
	const viewport = mobile
		? { width: 358, height: 590 }
		: { width: 1024, height: 576 };
	const folder = join(out, mobile ? "compact" : "wide");
	mkdirSync(folder);
	const page = await browser.newPage({
		viewport,
		deviceScaleFactor: 1,
		reducedMotion: "no-preference",
	});
	const errors = [];
	page.on("pageerror", (e) => errors.push(e.message));
	page.on("console", (msg) => {
		if (msg.type() === "error") errors.push(msg.text());
	});
	await page.route(/^https?:/, (route) => {
		errors.push("External request");
		return route.abort();
	});
	await page.addInitScript({
		content: `${clock}\nfilm.installVirtualClock({fps:${fps}});`,
	});
	await page.goto(pathToFileURL(preview).href);
	const stage = page.locator(".ss-stage");
	await stage.waitFor({ timeout: 15000 });
	await page.evaluate(async () => {
		const timer = window.__stageshow.clock;
		for (let i = 0; i < 60; i++) {
			await timer.flushLayout();
			await timer.step();
			if (document.querySelector('[data-mark="overview"]')) return;
		}
		throw new Error("Missing opening scene");
	});
	const rect = await stage.boundingBox();
	if (
		rect.width !== viewport.width ||
		rect.height !== viewport.height ||
		rect.x ||
		rect.y
	) {
		throw new Error("Unexpected composition size");
	}
	const cdp = await page.context().newCDPSession(page);
	const delta = page.locator(".delta");
	const start = await delta.boundingBox();
	const marks = {};
	let frame = 0;
	for (; frame < fps * 20; frame++) {
		const mark = await stage.getAttribute("data-mark");
		if (mark === "end") break;
		if (mark && !(mark in marks)) {
			marks[mark] = frame;
			const heading = await page
				.locator('.result[aria-hidden="false"] h2')
				.textContent();
			if (
				mark.startsWith("window-") &&
				heading !== scenes[Number(mark.slice(-1)) - 1]
			)
				throw new Error(heading);
		}
		const { data } = await cdp.send("Page.captureScreenshot", {
			format: "png",
			clip: { x: 0, y: 0, ...viewport, scale: mobile ? 1 : 1.25 },
			optimizeForSpeed: true,
		});
		writeFileSync(
			join(folder, `${String(frame).padStart(4, "0")}.png`),
			Buffer.from(data, "base64"),
		);
		await page.evaluate(() => window.__stageshow.clock.step());
	}
	const end = await delta.boundingBox();
	if (Math.abs(start.x - end.x) > 1 || Math.abs(start.y - end.y) > 1) {
		throw new Error("The cost difference shifts at the loop boundary.");
	}
	await page.close();
	if (
		errors.length ||
		frame >= fps * 20 ||
		Object.keys(marks).join() !== "overview,window-1,window-2,window-3"
	) {
		throw new Error(JSON.stringify({ errors, marks, frame }));
	}
	console.log({ viewport, frame, marks });
	return frame;
}

let wide, compact;
try {
	wide = await record(false);
	compact = await record(true);
} finally {
	await browser.close();
}

function encode(folder, ...options) {
	execFileSync(
		"ffmpeg",
		[
			"-hide_banner",
			"-loglevel",
			"error",
			"-n",
			"-framerate",
			String(fps),
			"-i",
			join(out, folder, "%04d.png"),
			"-an",
			...options,
		],
		{ stdio: "inherit" },
	);
}
encode(
	"wide",
	"-c:v",
	"libx264",
	"-crf",
	"16",
	"-preset",
	"fast",
	"-threads",
	"3",
	"-pix_fmt",
	"yuv420p",
	"-movflags",
	"+faststart",
	join(out, "monitoring.mp4"),
);
for (const [folder, file, width] of [
	["wide", "monitoring.gif", 960],
	["compact", "monitoring-mobile.gif", 358],
]) {
	encode(
		folder,
		"-filter_complex",
		`fps=12,scale=${width}:-1:flags=lanczos,split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle`,
		"-loop",
		"0",
		join(out, file),
	);
}

const sha256 = {};
for (const name of [
	"docs/index.html",
	"demo/stageshow/Monitoring.jsx",
	"demo/stageshow/monitoring.css",
	"demo/stageshow/render.mjs",
	"docs/media/monitoring.gif",
	"docs/media/monitoring-mobile.gif",
	"docs/media/monitoring.mp4",
]) {
	const path = name.startsWith("docs/media/")
		? join(out, name.slice("docs/media/".length))
		: join(root, name);
	sha256[name] = createHash("sha256").update(readFileSync(path)).digest("hex");
}
writeFileSync(
	join(out, "monitoring.json"),
	JSON.stringify({ scenes, fps, frames: { wide, compact }, sha256 }, null, 2) +
		"\n",
);
