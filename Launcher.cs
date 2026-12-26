// Windows 10/11 x64, .NET Framework 4.8. No external installer or elevation.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

[assembly: AssemblyTitle("LingoSpeak")]
[assembly: AssemblyProduct("LingoSpeak for Windows")]

internal static partial class Launcher {
    const string Repo = "sagitn/lingospeak-windows";
    const string Raw = "https://raw.githubusercontent.com/" + Repo + "/";
    const string Contents = "https://api.github.com/repos/" + Repo + "/contents/";
    const int MaxIndex = 262144;
    static readonly Encoding Utf8 = new UTF8Encoding(false, true);
    static string Root, Current, Previous, Cache, Versions;
    static FileStream Bundle;
    static Release Seed;
    static readonly Dictionary<string, long> Offsets = new Dictionary<string, long>();
    static int Downloads;
    static long Bytes;

    // The exclusive startup.lock covers this file for both the CLI and the tray.
    // Record the attempt before going online, even if the request will fail.
    sealed class UpdateHistory {
        internal const int PeriodMs = 12 * 60 * 60 * 1000;
        static string HistoryPath { get { return Path.Combine(Root, "update-check.json"); } }
        internal static long Now { get { return DateTimeOffset.UtcNow.ToUnixTimeMilliseconds(); } }
        public long AttemptUtcMs { get; set; }
        public long SuccessUtcMs { get; set; }
        public string LatestVersion { get; set; }

        internal static string LocalTime(long ms) {
            return ms <= 0 ? "" : DateTimeOffset.FromUnixTimeMilliseconds(ms).ToLocalTime()
                .ToString("yyyy-MM-dd HH:mm:ss", System.Globalization.CultureInfo.InvariantCulture);
        }
        internal int Remaining(long now) {
            if (AttemptUtcMs <= 0) return 0;
            return (int)Math.Max(0, PeriodMs - Math.Max(0, now - AttemptUtcMs));
        }
        internal static UpdateHistory Load() {
            try {
                if (File.Exists(HistoryPath)) {
                    var state = new JavaScriptSerializer().Deserialize<UpdateHistory>(
                        File.ReadAllText(HistoryPath, Utf8));
                    Version v;
                    if (state == null || state.AttemptUtcMs <= 0 || state.SuccessUtcMs < 0 ||
                        (state.SuccessUtcMs > 0 && !Version.TryParse(state.LatestVersion, out v)))
                        throw new InvalidDataException("检查记录无效");
                    LocalTime(checked(state.AttemptUtcMs + PeriodMs));
                    LocalTime(state.SuccessUtcMs);
                    return state;
                }
            } catch (Exception ex) { Log("无法读取更新检查记录：" + ex.Message); }
            return new UpdateHistory();
        }
        bool Save() {
            try {
                string temp = HistoryPath + ".new";
                File.WriteAllText(temp, new JavaScriptSerializer().Serialize(this), Utf8);
                if (File.Exists(HistoryPath)) File.Replace(temp, HistoryPath, null);
                else File.Move(temp, HistoryPath);
                return true;
            } catch (Exception ex) { Log("无法保存更新检查记录：" + ex.Message); return false; }
        }
        internal bool Begin(bool manual, long now) {
            if (!manual && Remaining(now) > 0) return false;
            AttemptUtcMs = now;
            if (Save() || manual) return true;
            Log("本次自动检查已跳过，可手动检查更新");
            return false;
        }
        internal void Verified(Version version) {
            SuccessUtcMs = Now;
            LatestVersion = version.ToString();
            Save();
        }
    }

    // Each check has its own transport choice, shared by the signed index and
    // the application files it references. A new check starts at Raw again.
    sealed class GitHubSource {
        readonly Func<string,Stream,int,int,bool> fetch;
        readonly Action<int> delay;
        bool useApi;
        internal GitHubSource() : this(TryFetch, System.Threading.Thread.Sleep) {}
        internal GitHubSource(Func<string,Stream,int,int,bool> read, Action<int> wait) {
            fetch = read;
            delay = wait;
        }
        internal void Get(string gitRef, string path, Stream dest, int limit, int timeout) {
            if (!useApi) {
                string url = Raw + gitRef + "/" + path;
                for (int attempt = 1; attempt <= 3; attempt++) {
                    if (fetch(url, dest, limit, timeout)) return;
                    if (attempt == 3) break;
                    int seconds = attempt == 1 ? 1 : 3;
                    Log("GitHub Raw HTTP 503：" + path + "，" + seconds + " 秒后重试");
                    delay(seconds * 1000);
                }
                useApi = true;
                Log("GitHub Raw 连续 3 次 HTTP 503，本次更新改用 GitHub API");
            }
            string api = Contents + path + "?ref=" + Uri.EscapeDataString(gitRef);
            if (!fetch(api, dest, limit, timeout)) throw new WebException("GitHub API HTTP 503");
            Log("GitHub API 已获取 " + path);
        }
    }

    class Item {
        internal string Name, Hash, Url;
        internal int Size;
        internal bool App { get { return Name.StartsWith("app/", StringComparison.Ordinal); } }
    }

    class Release {
        internal byte[] Index;
        internal Version Number;
        internal readonly GitHubSource Source;
        internal readonly List<Item> Items = new List<Item>();
        internal string App { get { return Path.Combine(Versions, Number.ToString()); } }
        internal string Runtime;
        internal Release(byte[] signed, GitHubSource source = null) {
            Source = source ?? new GitHubSource();
            Index = signed;
            int split = Array.IndexOf(signed, (byte)10);
            if (split <= 0 || signed.Length > MaxIndex) throw new InvalidDataException("版本清单无效");
            byte[] data = signed.Skip(split+1).ToArray();
            using (var rsa = new RSACryptoServiceProvider(new CspParameters(24) {
                    Flags = CspProviderFlags.CreateEphemeralKey })) {
                rsa.PersistKeyInCsp = false;
                rsa.FromXmlString(ReleaseKey.Xml);
                if (!rsa.VerifyData(data, "SHA256", Convert.FromBase64String(Utf8.GetString(signed, 0, split))))
                    throw new InvalidDataException("更新签名错误");
            }
            var lines = Utf8.GetString(data).TrimEnd('\n').Split('\n');
            if (!Regex.IsMatch(lines[0], @"^LingoSpeak/1\t\d+\.\d+\.\d+$"))
                throw new InvalidDataException("请从 GitHub Releases 获取新版启动器");
            Number = new Version(lines[0].Split('\t')[1]);
            var names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (string line in lines.Skip(1)) {
                string[] f = line.Split('\t');
                if (f.Length != 4 || !Regex.IsMatch(f[0], "^[0-9a-f]{64}$"))
                    throw new InvalidDataException("清单字段无效");
                var x = new Item { Hash=f[0], Size=int.Parse(f[1]), Name=f[2], Url=f[3] };
                if (x.Size < 1 || x.Size > 536870912 || !names.Add(x.Name) ||
                    !Regex.IsMatch(x.Name, @"^(app/([A-Za-z0-9_-]+/)*[\w.-]+\.(py|js|css|html|svg)|lib/[\w.+-]+\.(whl|zip))$"))
                    throw new InvalidDataException("更新文件名或大小无效");
                if (!x.App && !(x.Url.StartsWith("https://files.pythonhosted.org/packages/", StringComparison.Ordinal) ||
                           x.Url.StartsWith("https://www.python.org/ftp/python/", StringComparison.Ordinal) ||
                           x.Url.StartsWith("https://github.com/Genymobile/scrcpy/releases/download/", StringComparison.Ordinal)))
                    throw new InvalidDataException("依赖来源无效");
                Items.Add(x);
            }
            if (!names.Contains("app/desktop.py")) throw new InvalidDataException("缺少入口");
            var libs = Items.Where(x => !x.App).Select(x => x.Name + ":" + x.Hash);
            Runtime = Path.Combine(Root, "runtime", Digest(new MemoryStream(Utf8.GetBytes(string.Join("\n", libs)))).Substring(0,24));
        }
    }

    static string Digest(Stream s) {
        using (var hash = SHA256.Create())
            return BitConverter.ToString(hash.ComputeHash(s)).Replace("-", "").ToLowerInvariant();
    }
    static bool Valid(string path, Item x) {
        if (!File.Exists(path) || new FileInfo(path).Length != x.Size) return false;
        using (var s = File.OpenRead(path)) return Digest(s) == x.Hash;
    }
    static void ReadSeed() {
        // Ordered unmodified files, signed index, 32-bit index length, magic.
        Bundle.Seek(-8, SeekOrigin.End);
        var r = new BinaryReader(Bundle);
        int n = r.ReadInt32();
        if (n <= 0 || n > MaxIndex || r.ReadUInt32() != 0x3157534c)
            throw new InvalidDataException("请从 Releases 下载完整的 LingoSpeak.exe");
        long pos = Bundle.Seek(-8-n, SeekOrigin.End);
        Seed = new Release(r.ReadBytes(n));
        foreach (var item in Seed.Items.AsEnumerable().Reverse()) {
            pos -= item.Size;
            if (pos < 2) throw new InvalidDataException("内置资源不完整");
            Offsets[item.Hash] = pos;
        }
    }
    static void Copy(Stream input, Stream output, long limit, bool exact) {
        var buf = new byte[81920];
        while (limit > 0) {
            int n = input.Read(buf, 0, (int)Math.Min(buf.Length, limit));
            if (n == 0) {
                if (exact) throw new EndOfStreamException();
                return;
            }
            output.Write(buf, 0, n);
            limit -= n;
        }
        if (!exact && input.ReadByte() >= 0) throw new InvalidDataException("下载超出预期大小");
    }
    // Only a 503 before any bytes are written is retryable. Never retry a
    // partial response, invalid signature or hash via a different endpoint.
    static bool TryFetch(string url, Stream dest, int limit, int timeout) {
        var req = (HttpWebRequest)WebRequest.Create(url);
        req.Timeout = timeout;
        req.ReadWriteTimeout = timeout;
        req.UserAgent = "LingoSpeak-Windows/1";
        req.UseDefaultCredentials = false;
        bool api = url.StartsWith(Contents, StringComparison.Ordinal);
        if (api) req.Accept = "application/vnd.github.raw+json";
        if (api || url.StartsWith(Raw, StringComparison.Ordinal)) req.AllowAutoRedirect = false;
        else req.MaximumAutomaticRedirections = 5;
        HttpWebResponse response;
        try { response = (HttpWebResponse)req.GetResponse(); }
        catch (WebException ex) {
            using (var error = ex.Response as HttpWebResponse) {
                if (error != null && error.StatusCode == HttpStatusCode.ServiceUnavailable) return false;
            }
            throw;
        }
        using (response) {
            if (response.ResponseUri.Scheme != Uri.UriSchemeHttps) throw new InvalidDataException("需要 HTTPS");
            if (response.StatusCode != HttpStatusCode.OK) throw new WebException("HTTP " + (int)response.StatusCode);
            using (var input = response.GetResponseStream()) Copy(input, dest, limit, false);
        }
        return true;
    }
    static Release Latest(GitHubSource source = null) {
        if (source == null) source = new GitHubSource();
        using (var m = new MemoryStream()) {
            source.Get("main", "stable.txt", m, MaxIndex, 6000);
            return new Release(m.ToArray(), source);
        }
    }
    static string Obtain(Release v, Item x, bool offline) {
        string path = Path.Combine(Cache, x.Hash);
        if (Valid(path, x)) return path;
        string temp = path + ".part";
        try {
            using (var dest = File.Create(temp)) {
                long offset;
                if (Offsets.TryGetValue(x.Hash, out offset)) {
                    Bundle.Position = offset;
                    Copy(Bundle, dest, x.Size, true);
                } else {
                    if (offline) throw new IOException("本地缺少 " + x.Name);
                    Console.WriteLine("下载 {0}  {1:N0} B", x.Name, x.Size);
                    if (x.App) v.Source.Get("v" + v.Number, x.Name, dest, x.Size, 90000);
                    else if (!TryFetch(x.Url, dest, x.Size, 90000)) throw new WebException("依赖下载 HTTP 503");
                    Downloads++;
                    Bytes += x.Size;
                }
            }
            if (!Valid(temp, x)) throw new InvalidDataException("文件校验失败：" + x.Name);
            if (File.Exists(path)) File.Delete(path);
            File.Move(temp, path);
            return path;
        } finally { File.Delete(temp); }
    }
    static void Unpack(string archive, string name, string dir) {
        using (var input = File.OpenRead(archive))
        using (var z = new ZipArchive(input, ZipArchiveMode.Read)) {
            foreach (var e in z.Entries) {
                string f = e.FullName;
                if (f.EndsWith("/")) continue;
                if (f.Contains("\\") || f.Contains(":") || f.Split('/').Any(s => s == "" || s == "." || s == ".."))
                    throw new InvalidDataException("压缩包路径无效");
                if (name.StartsWith("lib/python-")) {
                    if (f == "python312._pth") continue;
                    f = "python/" + f;
                } else if (name.StartsWith("lib/scrcpy-")) {
                    f = "tools/" + f.Substring(f.IndexOf('/') + 1);
                } else if (f.Contains(".data/")) {
                    if (!name.StartsWith("lib/msvc_runtime-") ||
                        !Regex.IsMatch(f, @"^[^/]+\.data/data/[^/]+\.dll$")) continue;
                    f = "python/" + Path.GetFileName(f);
                } else f = "site/" + f;
                string dst = Path.GetFullPath(Path.Combine(dir, f));
                if (!dst.StartsWith(dir + "\\", StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException();
                Directory.CreateDirectory(Path.GetDirectoryName(dst));
                using (var src = e.Open())
                using (var file = new FileStream(dst, FileMode.CreateNew)) src.CopyTo(file);
            }
        }
    }
    static void InstallRuntime(Release v, bool offline) {
        if (Directory.Exists(v.Runtime)) return;
        Console.WriteLine("正在准备独立运行环境，首次启动可能需要一些时间…");
        string temp = v.Runtime + "." + Guid.NewGuid().ToString("N").Substring(0,8);
        Directory.CreateDirectory(temp);
        try {
            foreach (var x in v.Items.Where(i => !i.App))
                Unpack(Obtain(v, x, offline), x.Name, temp);
            File.WriteAllText(Path.Combine(temp, @"python\python312._pth"),
                              "python312.zip\n.\n..\\site\n", Utf8);
            Directory.Move(temp, v.Runtime);
        } finally { if (Directory.Exists(temp)) Directory.Delete(temp, true); }
    }
    static ProcessStartInfo Child(Release v, string extra) {
        string work = Path.Combine(Root, "data");
        Directory.CreateDirectory(work);
        string entry = Path.Combine(v.App, "desktop.py");
        return new ProcessStartInfo(Path.Combine(v.Runtime, @"python\python.exe"),
                    "-B -X utf8 \"" + entry + "\"" + extra) {
            WorkingDirectory=work, UseShellExecute=false, CreateNoWindow=true,
            RedirectStandardInput=true, RedirectStandardOutput=true, RedirectStandardError=true,
            StandardOutputEncoding=Utf8, StandardErrorEncoding=Utf8
        };
    }
    static int SelfTest(Release v) {
        using (var p = Process.Start(Child(v, " --self-test"))) {
            var output = p.StandardOutput.ReadToEndAsync();
            var errors = p.StandardError.ReadToEndAsync();
            if (!p.WaitForExit(120000)) { p.Kill(); throw new TimeoutException("运行环境自检超时"); }
            p.WaitForExit();
            Console.Write(output.Result);
            Console.Error.Write(errors.Result);
            return p.ExitCode;
        }
    }
    static void CheckApp(Release v) {
        foreach (var x in v.Items.Where(i => i.App))
            if (!Valid(Path.Combine(v.App, x.Name.Substring(4)), x))
                throw new InvalidDataException("应用校验失败：" + x.Name);
    }
    static void Prepare(Release v, bool offline) {
        Downloads = 0;
        Bytes = 0;
        Console.WriteLine("准备版本 {0}", v.Number);
        InstallRuntime(v, offline);
        if (!Directory.Exists(v.App)) {
            string temp = v.App + "." + Guid.NewGuid().ToString("N");
            Directory.CreateDirectory(temp);
            try {
                foreach (var x in v.Items.Where(i => i.App)) {
                    string dst = Path.Combine(temp, x.Name.Substring(4));
                    Directory.CreateDirectory(Path.GetDirectoryName(dst));
                    File.Copy(Obtain(v, x, offline), dst);
                }
                Directory.Move(temp, v.App);
            } finally { if (Directory.Exists(temp)) Directory.Delete(temp, true); }
        }
        CheckApp(v);
        if (SelfTest(v) != 0) throw new InvalidDataException("新版自检未通过");
    }
    static void Commit(Release v) {
        string next = Current + ".new";
        File.WriteAllBytes(next, v.Index);
        if (File.Exists(Current)) File.Replace(next, Current, Previous);
        else File.Move(next, Current);
        Console.WriteLine("已启用 {0}，联网下载 {1} 个文件，共 {2:N0} B。", v.Number, Downloads, Bytes);
        Log("已启用 " + v.Number + "，下载 " + Downloads + " 个文件 / " + Bytes + " B");
    }
    static void Activate(Release v, bool offline) {
        Prepare(v, offline);
        Commit(v);
    }
    static int Start(string[] args) {
        ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12;
        Current = Path.Combine(Root, "current.txt");
        Previous = Path.Combine(Root, "previous.txt");
        Cache = Directory.CreateDirectory(Path.Combine(Root, "cache")).FullName;
        Versions = Directory.CreateDirectory(Path.Combine(Root, "versions")).FullName;
        ReadSeed();
        Release v = File.Exists(Current) ? new Release(File.ReadAllBytes(Current)) : null;
        bool rollback = args.Contains("--rollback"), check = args.Contains("--check");
        bool offline = args.Contains("--offline") || rollback;
        if (rollback) {
            if (v == null || !File.Exists(Previous)) throw new IOException("没有可回退的版本");
            var old = new Release(File.ReadAllBytes(Previous));
            if (old.Number >= v.Number) throw new IOException("已经回退");
            if (old.Number < new Version(1,1,0)) throw new IOException("回退控制台版请使用对应的旧版 EXE");
            Activate(old, true);
            return 0;
        }
        if (v == null) {
            Activate(Seed, true);
            v = Seed;
        }
        var history = UpdateHistory.Load();
        if (check) {
            if (offline) { Log("离线模式，已跳过检查"); return 0; }
            history.Begin(true, UpdateHistory.Now);
            var candidate = Latest();
            history.Verified(candidate.Number);
            Console.WriteLine("本机 {0}，线上 {1}。", v.Number, candidate.Number);
            Log("本机 " + v.Number + "，线上 " + candidate.Number);
            return 0;
        }
        Version high = v.Number;
        if (File.Exists(Previous) && !args.Contains("--update")) {
            var prev = new Release(File.ReadAllBytes(Previous));
            if (prev.Number > high) high = prev.Number;
        }
        if (Seed.Number > high || v.Number < new Version(1,1,0)) {
            Activate(Seed, true); v = Seed;
            if (v.Number > high) high = v.Number;
        }
        if (Interactive(args)) {
            CheckApp(v);
            return RunTray(v, args, high, history);
        }
        try {
            if (!offline && history.Begin(args.Contains("--update"), UpdateHistory.Now)) {
                Console.WriteLine("检查 GitHub 更新…");
                var latest = Latest();
                history.Verified(latest.Number);
                if (latest.Number > high) { Activate(latest, false); v = latest; }
                else Console.WriteLine("没有待安装的更新。");
            }
        } catch (Exception ex) {
            Console.Error.WriteLine("更新未完成，保留 {0}：{1}", v.Number, ex.Message);
            Log("更新未完成，保留 " + v.Number + "：" + ex.Message);
            if (args.Contains("--update")) return 2;
        }
        CheckApp(v);
        Console.WriteLine("LingoSpeak {0}", v.Number);
        Log("LingoSpeak " + v.Number);
        if (args.Contains("--update")) return 0;
        return SelfTest(v);
    }
    static bool Interactive(string[] args) {
        return !args.Any(x => x=="--self-test" || x=="--check" || x=="--rollback" || x=="--update");
    }
    [STAThread]
    public static int Main(string[] args) {
        // A Windows GUI process may have redirected pipes without a console.
        Console.SetOut(new StreamWriter(Console.OpenStandardOutput(), Utf8) { AutoFlush=true });
        Console.SetError(new StreamWriter(Console.OpenStandardError(), Utf8) { AutoFlush=true });
        string exe = Assembly.GetExecutingAssembly().Location;
        Root = args.Contains("--portable") ? Path.Combine(Path.GetDirectoryName(exe), "LingoSpeak.local")
            : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "LingoSpeak");
        try {
            Directory.CreateDirectory(Root);
            if (Interactive(args) && SkipScheduled(args)) return 0;
            FileStream file;
            try {
                file = new FileStream(Path.Combine(Root, "startup.lock"), FileMode.OpenOrCreate,
                                      FileAccess.ReadWrite, FileShare.None);
            } catch (IOException) {
                if (!Interactive(args)) throw;
                if (!args.Contains("--scheduled") && !args.Contains("--no-browser")) OpenPage();
                return 0;
            }
            using (file)
            using (Bundle = File.OpenRead(exe))
                return Start(args);
        } catch (Exception ex) {
            Console.Error.WriteLine("启动失败：{0}", ex.Message);
            Log("启动失败：" + ex.Message);
            if (Interactive(args) && !args.Contains("--scheduled"))
                System.Windows.Forms.MessageBox.Show(ex.Message, "LingoSpeak 启动失败");
            return 1;
        }
    }
}
