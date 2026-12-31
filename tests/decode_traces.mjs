// Print traces decoded by the explorer's reader. test_traces.py compares them with Python.
import fs from "node:fs";
import zlib from "node:zlib";
import { readCurve } from "../src/codec_bench/web/traces.mjs";

const decoded = process.argv.slice(2).map((file) => {
    try {
        return readCurve(new Uint8Array(zlib.gunzipSync(fs.readFileSync(file))));
    } catch (error) {
        return error.message;
    }
});
console.log(JSON.stringify(decoded));
