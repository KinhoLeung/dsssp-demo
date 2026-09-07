#!/usr/bin/env node

import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";

const [, , inputArg, outputArg] = process.argv;

if (!inputArg || !outputArg) {
  console.error("用法: node scripts/compress-json.mjs <input.json> <output.json.gz>");
  process.exit(1);
}

const inputPath = path.resolve(inputArg);
const outputPath = path.resolve(outputArg);
const sourceText = fs.readFileSync(inputPath, "utf8");
const value = JSON.parse(sourceText);

// JSON.stringify 会移除缩进和换行，生成适合传输的紧凑 JSON。
const compactText = JSON.stringify(value);
const compressed = zlib.gzipSync(Buffer.from(compactText, "utf8"), {
  level: 9
});

fs.mkdirSync(path.dirname(outputPath), { recursive: true });
fs.writeFileSync(outputPath, compressed);

console.log(JSON.stringify({
  input: inputPath,
  output: outputPath,
  inputBytes: Buffer.byteLength(sourceText),
  compactBytes: Buffer.byteLength(compactText),
  gzipBytes: compressed.byteLength,
  compressionRatio: Number((compressed.byteLength / Buffer.byteLength(sourceText)).toFixed(4)),
  gzipHeader: compressed.subarray(0, 3).toString("hex")
}, null, 2));
