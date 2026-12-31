import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";

const CODE_EXTENSIONS = new Set([".ts", ".tsx", ".js", ".jsx", ".css", ".scss", ".mjs"]);
const EXCLUDED_DIRS = new Set([
  "coverage",
  "dist",
  "dist-demo",
  "node_modules",
  "output",
  "playwright-report",
  "test-results",
]);
const SIGNALS = [
  ["localStorage", "localStorage"],
  ["sessionStorage", "sessionStorage"],
  ["catch", "catch ("],
  ["error.message", "error.message"],
  ["String(error)", "String(error)"],
  ["console.", "console."],
  ["dangerouslySetInnerHTML", "dangerouslySetInnerHTML"],
  ["innerHTML", "innerHTML"],
  ["TODO", "TODO"],
  ["FIXME", "FIXME"],
];
const SURFACE_PREFIXES = [
  "admin",
  "manager",
  "portal",
  "browser",
  "ceph-admin",
  "storage-ops",
  "organization",
];

function resolveFrontendRoot() {
  const cwd = process.cwd();
  if (fs.existsSync(path.join(cwd, "src")) && fs.existsSync(path.join(cwd, "package.json"))) {
    return cwd;
  }
  const nested = path.join(cwd, "frontend");
  if (fs.existsSync(path.join(nested, "src")) && fs.existsSync(path.join(nested, "package.json"))) {
    return nested;
  }
  throw new Error("Unable to find frontend root. Run from the repository root or frontend/.");
}

function walkFiles(dir, output = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (entry.isDirectory()) {
      if (!EXCLUDED_DIRS.has(entry.name)) {
        walkFiles(path.join(dir, entry.name), output);
      }
      continue;
    }
    if (entry.isFile()) {
      output.push(path.join(dir, entry.name));
    }
  }
  return output;
}

// Inventory only tracked sources: local builds (dist, dist-demo), coverage and
// editor artifacts must never change the counts. Falls back to a filesystem
// walk with the exclusion list when git is unavailable.
function trackedFiles(root) {
  const result = spawnSync("git", ["ls-files", "-z", "--", "."], {
    cwd: root,
    encoding: "utf8",
    maxBuffer: 128 * 1024 * 1024,
  });
  if (result.status !== 0 || typeof result.stdout !== "string") {
    return null;
  }
  return result.stdout
    .split("\0")
    .filter(Boolean)
    .map((rel) => path.join(root, rel))
    .filter((file) => fs.existsSync(file));
}

function codeFiles(root) {
  const tracked = trackedFiles(root);
  if (tracked !== null) {
    return {
      files: tracked.filter((file) => CODE_EXTENSIONS.has(path.extname(file))),
      source: "git-tracked files",
    };
  }
  return {
    files: walkFiles(root).filter((file) => CODE_EXTENSIONS.has(path.extname(file))),
    source: "filesystem walk (fallback; git unavailable)",
  };
}

function countLines(file) {
  const text = fs.readFileSync(file, "utf8");
  if (text.length === 0) return 0;
  return text.split(/\r\n|\r|\n/).length;
}

function relative(root, file) {
  return path.relative(root, file).split(path.sep).join("/");
}

function isTestSourceFile(frontendRoot, file) {
  const rel = relative(frontendRoot, file);
  return (
    rel.startsWith("src/test/") ||
    rel.includes("/__tests__/") ||
    /\.(test|spec)\.[^.]+$/.test(rel)
  );
}

function byTopLevel(root, files, depth) {
  const totals = new Map();
  for (const file of files) {
    const rel = relative(root, file);
    const parts = rel.split("/");
    const key = parts.slice(0, Math.min(depth, parts.length)).join("/");
    totals.set(key, (totals.get(key) ?? 0) + countLines(file));
  }
  return [...totals.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
}

function signalCounts(frontendRoot, files) {
  const inventoryScript = path.join(frontendRoot, "scripts", "refactor-inventory.mjs");
  const scannedFiles = files.filter((file) => file !== inventoryScript);
  return SIGNALS.map(([label, pattern]) => {
    let occurrences = 0;
    const touchedFiles = new Set();
    for (const file of scannedFiles) {
      const text = fs.readFileSync(file, "utf8");
      const count = text.split(pattern).length - 1;
      if (count > 0) {
        occurrences += count;
        touchedFiles.add(file);
      }
    }
    return { label, occurrences, files: touchedFiles.size };
  });
}

function surfaceOf(fullPath) {
  const pathOnly = fullPath.split("#")[0];
  const firstSegment = pathOnly.split("/").filter(Boolean)[0] ?? "";
  return SURFACE_PREFIXES.includes(firstSegment) ? firstSegment : "shared";
}

// Authoritative route surface counts come from the real route graph
// (createAppRoutes), walked with the same join rule as the route snapshot
// test: index routes count as their own entry, children inherit the joined
// parent path, and formatting or nesting changes in router.tsx cannot alter
// the result.
async function routeGraphEntries(frontendRoot) {
  const { createServer } = await import("vite");
  const server = await createServer({
    root: frontendRoot,
    configFile: path.join(frontendRoot, "vite.config.ts"),
    server: { middlewareMode: true },
    appType: "custom",
    logLevel: "silent",
  });
  try {
    const module = await server.ssrLoadModule("/src/router.tsx");
    const entries = [];
    const walk = (routeList, base) => {
      for (const route of routeList) {
        const current = route.path
          ? route.path.startsWith("/")
            ? route.path
            : `${base === "/" ? "" : base}/${route.path}`.replace(/\/+/g, "/")
          : base || "/";
        if (route.index) {
          entries.push(`${current}#index`);
        } else if (route.path) {
          entries.push(current);
        }
        walk(route.children ?? [], current);
      }
    };
    walk(module.createAppRoutes(), "");
    return entries;
  } finally {
    await server.close();
  }
}

// Indicative fallback only: the lexical parse misses index routes and can be
// perturbed by formatting or nesting changes in router.tsx.
function lexicalRouteSurfaces(frontendRoot) {
  const routerPath = path.join(frontendRoot, "src", "router.tsx");
  if (!fs.existsSync(routerPath)) return [];
  const lines = fs.readFileSync(routerPath, "utf8").split(/\r\n|\r|\n/);
  const surfaces = [];
  let currentSurface = "shared";
  for (const line of lines) {
    if (!line.includes("<Route")) continue;
    const pathValue = /\bpath="([^"]+)"/.exec(line)?.[1];
    if (!pathValue) continue;
    if (pathValue.startsWith("/")) {
      currentSurface = surfaceOf(pathValue);
    }
    surfaces.push(pathValue.startsWith("/") ? surfaceOf(pathValue) : currentSurface);
  }
  return surfaces;
}

function surfaceTotals(surfaces) {
  const totals = new Map();
  for (const surface of surfaces) {
    totals.set(surface, (totals.get(surface) ?? 0) + 1);
  }
  return [...totals.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
}

function printList(title, rows, formatter, limit = rows.length) {
  console.log(`\n## ${title}`);
  for (const row of rows.slice(0, limit)) {
    console.log(`- ${formatter(row)}`);
  }
}

const frontendRoot = resolveFrontendRoot();
const srcRoot = path.join(frontendRoot, "src");
const { files: frontendFiles, source: fileSource } = codeFiles(frontendRoot);
const { files: srcFiles } = codeFiles(srcRoot);
const productionSrcFiles = srcFiles.filter(
  (file) => !isTestSourceFile(frontendRoot, file),
);
const testSrcFiles = srcFiles.filter((file) =>
  isTestSourceFile(frontendRoot, file),
);
const largest = productionSrcFiles
  .map((file) => ({ file: relative(frontendRoot, file), lines: countLines(file) }))
  .sort((a, b) => b.lines - a.lines || a.file.localeCompare(b.file));
const srcAreaTotals = byTopLevel(srcRoot, productionSrcFiles, 2);
const topLevelTotals = byTopLevel(frontendRoot, frontendFiles, 1);

console.log("# Frontend Refactor Inventory");
console.log(`Generated from: ${frontendRoot}`);
console.log(`File enumeration: ${fileSource}`);
console.log(`Frontend code files: ${frontendFiles.length}`);
console.log(`Frontend code lines: ${frontendFiles.reduce((sum, file) => sum + countLines(file), 0)}`);
console.log(`Production source files: ${productionSrcFiles.length}`);
console.log(`Production source lines: ${productionSrcFiles.reduce((sum, file) => sum + countLines(file), 0)}`);
console.log(`Test source files: ${testSrcFiles.length}`);
console.log(`Test source lines: ${testSrcFiles.reduce((sum, file) => sum + countLines(file), 0)}`);

printList("Largest Top-Level Areas (all code)", topLevelTotals, ([area, lines]) => `${area}: ${lines} lines`, 12);
printList("Largest Production src Areas", srcAreaTotals, ([area, lines]) => `${area}: ${lines} lines`, 20);
printList("Largest Production Files", largest, ({ file, lines }) => `${file}: ${lines} lines`, 20);
printList(
  "Production Hardening Signals",
  signalCounts(frontendRoot, productionSrcFiles),
  ({ label, occurrences, files }) => `${label}: ${occurrences} occurrences in ${files} files`
);

let routeSurfaces;
let routeSource;
try {
  routeSurfaces = (await routeGraphEntries(frontendRoot)).map(surfaceOf);
  routeSource = "route graph (createAppRoutes), index routes included";
} catch (error) {
  routeSurfaces = lexicalRouteSurfaces(frontendRoot);
  routeSource = `lexical parse of src/router.tsx (indicative; route graph unavailable: ${error?.message ?? error})`;
}
printList(
  "Route Surface Counts",
  surfaceTotals(routeSurfaces),
  ([surface, count]) => `${surface}: ${count} routed path(s)`
);
console.log(`\nRoute count source: ${routeSource}`);
console.log(`Routed entries: ${routeSurfaces.length}`);