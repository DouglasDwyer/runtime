// Licensed to the .NET Foundation under one or more agreements.
// The .NET Foundation licenses this file to you under the MIT license.

using System;
using System.IO;
using System.Runtime.InteropServices.JavaScript;
using System.Threading;
using System.Threading.Tasks;

public partial class Test
{
    [JSImport("add", "main.mjs")]
    private static partial int Add(int a, int b);

    [JSImport("delayed", "main.mjs")]
    private static partial Task<int> Delayed(int value);

    [JSImport("makeObj", "main.mjs")]
    private static partial JSObject MakeObj();

    [JSImport("readValue", "main.mjs")]
    private static partial int ReadValue(JSObject obj);

    [JSImport("callLater", "main.mjs")]
    private static partial void CallLater([JSMarshalAs<JSType.Function<JSType.Number>>] Action<int> callback);

    [JSExport]
    public static int Square(int x) => x * x;

    [JSExport]
    public static Task<int> SquareAsync(int x) => Task.Run(() => x * x);

    private static int s_stop;
    private static int s_finalized;

    [ThreadStatic]
    private static int t_value;

    private sealed class Finalizable
    {
        ~Finalizable() => Interlocked.Increment(ref s_finalized);
    }

    [System.Runtime.CompilerServices.MethodImpl(System.Runtime.CompilerServices.MethodImplOptions.NoInlining)]
    private static bool UseRegexOnWorker() => System.Text.RegularExpressions.Regex.IsMatch("hello", "l+");

    public static int Main(string[] args)
    {
        Console.WriteLine($"ProcessorCount={Environment.ProcessorCount} multithreading={System.Runtime.CompilerServices.RuntimeFeature.IsMultithreadingSupported}");

        int threadId = 0;
        var thread = new Thread(() => threadId = Environment.CurrentManagedThreadId);
        thread.Start();
        thread.Join();
        Console.WriteLine($"thread ran with managed id {threadId}");

        int sum = 0;
        Parallel.For(0, 1000, i => Interlocked.Add(ref sum, i));
        Console.WriteLine($"Parallel.For sum={sum}");

        int result = Task.Run(() => Environment.CurrentManagedThreadId).GetAwaiter().GetResult();
        Console.WriteLine($"Task.Run on managed id {result}");

        bool matched = Task.Run(UseRegexOnWorker).GetAwaiter().GetResult();
        Console.WriteLine($"Regex first used on a worker thread: {matched}");

        var spinners = new Thread[2];
        for (int i = 0; i < spinners.Length; i++)
        {
            spinners[i] = new Thread(() => { while (Volatile.Read(ref s_stop) == 0) { } });
            spinners[i].Start();
        }
        Thread.Sleep(50);
        for (int i = 0; i < 3; i++) GC.Collect();
        Volatile.Write(ref s_stop, 1);
        foreach (var t in spinners) t.Join();
        Console.WriteLine($"GC.Collect with spinning threads done, gen0={GC.CollectionCount(0)}");

        object gate = new object();
        int locked = 0;
        var lockers = new Thread[4];
        for (int i = 0; i < lockers.Length; i++)
        {
            lockers[i] = new Thread(() => { for (int j = 0; j < 5000; j++) lock (gate) locked++; });
            lockers[i].Start();
        }
        foreach (var t in lockers) t.Join();
        Console.WriteLine($"lock contention: {locked}");

        t_value = 7;
        int workerValue = 0;
        var tlsThread = new Thread(() => { t_value = 99; workerValue = t_value; });
        tlsThread.Start();
        tlsThread.Join();
        Console.WriteLine($"[ThreadStatic] main={t_value} worker={workerValue}");

        Exception caught = null;
        var thrower = new Thread(() => { try { throw new InvalidOperationException(); } catch (Exception e) { caught = e; } });
        thrower.Start();
        thrower.Join();
        Console.WriteLine($"exception caught on a worker: {caught != null}");

        var allocators = new Thread[3];
        for (int i = 0; i < allocators.Length; i++)
        {
            allocators[i] = new Thread(() => { for (int j = 0; j < 1000; j++) _ = new Finalizable(); });
            allocators[i].Start();
        }
        foreach (var t in allocators) t.Join();
        for (int i = 0; i < 5; i++) { GC.Collect(); GC.WaitForPendingFinalizers(); }
        Console.WriteLine($"finalizers run: {s_finalized}/3000");

        int sumFromJS = Add(2, 3);
        int delayed = Delayed(7).GetAwaiter().GetResult();
        int sumOnPoolThread = Task.Run(() => Add(10, 20)).GetAwaiter().GetResult();
        Console.WriteLine($"JSImport from Main: {sumFromJS}, with a promise: {delayed}, from a pool thread: {sumOnPoolThread}");

        File.WriteAllText("/tmp/threads-sample.txt", "from Main");
        string fileOnWorker = Task.Run(() => File.ReadAllText("/tmp/threads-sample.txt")).GetAwaiter().GetResult();

        var blocks = new byte[40][];
        Parallel.For(0, blocks.Length, i => blocks[i] = new byte[4 * 1024 * 1024]);
        GC.Collect();
        bool heapGrew = Array.TrueForAll(blocks, b => b != null && b.Length == 4 * 1024 * 1024);

        JSObject obj = MakeObj();
        int objectOnPoolThread = Task.Run(() => ReadValue(obj)).GetAwaiter().GetResult();
        using var called = new ManualResetEventSlim(false);
        int callbackValue = 0;
        CallLater(v => { callbackValue = v; called.Set(); });
        called.Wait(10000);
        Console.WriteLine($"file on a worker: {fileOnWorker}, heap grew: {heapGrew}, JSObject on a pool thread: {objectOnPoolThread}, JS callback: {callbackValue}");

        Console.WriteLine($"interpreter compiled {System.Runtime.JitInfo.GetCompiledMethodCount()} methods");

        return sum == 499500 && threadId != 0 && matched && locked == 20000 && t_value == 7 && workerValue == 99 && caught != null && s_finalized == 3000 && sumFromJS == 5 && delayed == 7 && sumOnPoolThread == 30 && fileOnWorker == "from Main" && heapGrew && objectOnPoolThread == 42 && callbackValue == 5 ? 0 : 1;
    }
}
