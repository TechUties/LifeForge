const fs = require("fs");
const { spawn } = require("child_process");

const secretPath = "/run/secrets/egress_mcp_playwright";
let password = "";
if (fs.existsSync(secretPath)) {
  password = fs.readFileSync(secretPath, "utf8").trim();
}
const doc = JSON.parse(fs.readFileSync("/app/lar-config.json", "utf8"));
doc.browser.launchOptions.proxy.password = password;
delete doc.browser.launchOptions.credentialPath;
fs.writeFileSync("/tmp/lar-config.json", JSON.stringify(doc));
const args = process.argv.slice(2).map((item) =>
  item === "/app/lar-config.json" ? "/tmp/lar-config.json" : item
);
const child = spawn(args[0], args.slice(1), { stdio: "inherit" });
child.on("exit", (code) => process.exit(code == null ? 1 : code));
