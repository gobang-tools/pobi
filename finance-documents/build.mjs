import { build } from "esbuild";
import { readFile, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
const here = fileURLToPath(new URL(".", import.meta.url));
const samples = {};
for (const kind of ["card", "policy"])
  samples[kind] = (
    await readFile(new URL("samples/" + kind + ".pdf", import.meta.url))
  ).toString("base64");
const library = await build({
  absWorkingDir: here,
  entryPoints: ["reader.mjs"],
  bundle: true,
  write: false,
  format: "iife",
  target: "es2022",
  minify: true,
  legalComments: "inline",
  define: { SAMPLE_PDFS: JSON.stringify(samples), "import.meta.url": '""' },
});
const script = library.outputFiles[0].text.replace(/<\/script/gi, "<\\/script");
const license = await readFile(
  new URL("node_modules/pdfjs-dist/LICENSE", import.meta.url),
  "utf8",
);
const conversationStyles = await readFile(new URL("conversation.css", import.meta.url), "utf8");
const layout = await readFile(new URL("layout.html", import.meta.url), "utf8");
await writeFile(
  new URL("../mobile/assets/finance/index.html", import.meta.url),
  layout.replace("/* conversation styles */", conversationStyles).replace(
    "<!-- reader -->",
    () =>
      "<template id=third-party-license>" +
      license.replaceAll("&", "&amp;").replaceAll("<", "&lt;") +
      "</template><script>" +
      script +
      "</script>",
  ),
);

const portfolio = await build({
  absWorkingDir: here,
  entryPoints: ["portfolio-ui.mjs"],
  bundle: true,
  write: false,
  format: "iife",
  target: "es2022",
  minify: true,
});
const portfolioLayout = await readFile(
  new URL("portfolio.html", import.meta.url),
  "utf8",
);
await writeFile(
  new URL("../mobile/assets/finance/portfolio.html", import.meta.url),
  portfolioLayout.replace("/* conversation styles */", conversationStyles).replace(
    "<!-- portfolio -->",
    () =>
      "<script>" +
      portfolio.outputFiles[0].text.replace(/<\/script/gi, "<\\/script") +
      "</script>",
  ),
);
