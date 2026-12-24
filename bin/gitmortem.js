#!/usr/bin/env node

// Runs the Python CLI from a private virtual environment. Installing into the system Python is
// blocked on most current Linux distributions and by Homebrew (PEP 668).

const { spawnSync } = require("node:child_process");
const { createHash } = require("node:crypto");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const PACKAGE_ROOT = path.resolve(__dirname, "..");
const IS_WINDOWS = process.platform === "win32";
const PYTHON_CANDIDATES = [
  ...(IS_WINDOWS ? [{ command: "py", args: ["-3"] }] : []),
  { command: "python3", args: [] },
  { command: "python", args: [] }
];

function fail(message) {
  console.error(`gitmortem: ${message}`);
  process.exit(1);
}

function pipSource() {
  const override = process.env.GITMORTEM_PIP_SOURCE;
  if (!override) {
    return PACKAGE_ROOT;
  }
  return fs.existsSync(override) ? path.resolve(override) : override;
}

function dataDirectory() {
  const base = IS_WINDOWS
    ? process.env.LOCALAPPDATA || path.join(os.homedir(), "AppData", "Local")
    : process.env.XDG_DATA_HOME || path.join(os.homedir(), ".local", "share");
  return path.join(base, "gitmortem-npm");
}

// Changes whenever the bundled Python source does, so an npm update also updates the environment.
function fingerprint(source) {
  const hash = createHash("sha256").update(source);
  if (source === PACKAGE_ROOT) {
    const packageDirectory = path.join(PACKAGE_ROOT, "gitmortem");
    const modules = fs.readdirSync(packageDirectory).filter((name) => name.endsWith(".py"));
    const files = modules.sort().map((name) => path.join(packageDirectory, name));
    for (const file of [path.join(PACKAGE_ROOT, "pyproject.toml"), ...files]) {
      hash.update(fs.readFileSync(file));
    }
  }
  return hash.digest("hex");
}

function findPython() {
  const check = "import sys; sys.exit(sys.version_info < (3, 10))";
  return PYTHON_CANDIDATES.find(
    ({ command, args }) =>
      spawnSync(command, [...args, "-c", check], { stdio: "ignore" }).status === 0
  );
}

function install(directory, environment, source) {
  const python = findPython();
  if (!python) {
    fail("Python 3.10 or newer is required.");
  }

  console.error("gitmortem: setting up the Python environment (first run, or after an update)...");
  fs.mkdirSync(directory, { recursive: true });
  // Progress goes to stderr to keep stdout for the report. Running from our own directory keeps
  // Python from importing modules out of the repository the user is in.
  const options = { cwd: directory, stdio: ["ignore", 2, 2] };
  const steps = [
    [python.command, [...python.args, "-m", "venv", "--clear", environment]],
    [
      executable(environment, "python"),
      ["-m", "pip", "install", "--quiet", "--disable-pip-version-check", source]
    ]
  ];
  for (const [command, args] of steps) {
    if (spawnSync(command, args, options).status !== 0) {
      fail("could not set up the Python environment, see the output above.");
    }
  }
}

function executable(environment, name) {
  return IS_WINDOWS
    ? path.join(environment, "Scripts", `${name}.exe`)
    : path.join(environment, "bin", name);
}

// A virtual environment points at the system Python and stops working when that is upgraded to
// another minor version or removed, so the stamp also records which interpreter was used.
function stampFor(environment, expected) {
  return `${expected}\n${fs.realpathSync(executable(environment, "python"))}`;
}

function isCurrent(stamp, environment, expected) {
  try {
    return fs.readFileSync(stamp, "utf8") === stampFor(environment, expected);
  } catch {
    return false;
  }
}

function main() {
  const directory = dataDirectory();
  const environment = path.join(directory, "venv");
  const stamp = path.join(environment, "gitmortem-source");
  const source = pipSource();
  const expected = fingerprint(source);

  if (!isCurrent(stamp, environment, expected)) {
    install(directory, environment, source);
    fs.writeFileSync(stamp, stampFor(environment, expected));
  }

  const result = spawnSync(executable(environment, "gitmortem"), process.argv.slice(2), {
    stdio: "inherit"
  });
  if (result.error) {
    fail(result.error.message);
  }
  process.exit(result.status ?? 1);
}

main();
