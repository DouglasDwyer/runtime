// Licensed to the .NET Foundation under one or more agreements.
// The .NET Foundation licenses this file to you under the MIT license.

import { dotnet } from './_framework/dotnet.js'

const api = await dotnet
    .withDiagnosticTracing(false)
    .create();

api.setModuleImports("main.mjs", {
    add: (a, b) => a + b,
    delayed: (value) => new Promise(resolve => setTimeout(() => resolve(value), 20)),
    makeObj: () => ({ value: 42 }),
    readValue: (obj) => obj.value,
});

let ticks = 0;
const timer = setInterval(() => ticks++, 5);
const exitCode = await api.runMain();
clearInterval(timer);

console.log(`page thread ran ${ticks} timer ticks while Main was running`);

const exports = await api.getAssemblyExports("Wasm.Console.Node.Threads.Sample");
let syncExport = "allowed";
try {
    exports.Test.Square(6);
} catch (error) {
    syncExport = error.message;
}
const squareAsync = await exports.Test.SquareAsync(7);
console.log(`JSExport from JS: ${squareAsync}, synchronous export: ${syncExport}`);
const result = exitCode === 0 && ticks > 20 && syncExport === "Cannot call synchronous C# methods." && squareAsync === 49 ? 0 : 1;
console.log(`WASM EXIT ${result}`);
if (typeof window === "undefined") {
    api.exit(result);
}
