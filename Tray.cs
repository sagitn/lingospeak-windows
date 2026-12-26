using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;

internal static partial class Launcher {
    static readonly object LogLock = new object();
    static string Exe { get { return Assembly.GetExecutingAssembly().Location; } }
    static void Log(string line) {
        if (String.IsNullOrWhiteSpace(line)) return;
        lock (LogLock) {
            try {
                string path = Path.Combine(Root,"launcher.log");
                if (File.Exists(path) && new FileInfo(path).Length > 1048576) {
                    File.Copy(path,path+".old",true);
                    File.Delete(path);
                }
                File.AppendAllText(path, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss ") + line + "\r\n", Utf8);
            } catch (Exception) {}
        }
    }
    static void OpenPage() {
        int port;
        if (!int.TryParse(Environment.GetEnvironmentVariable("LINGO_WEB_PORT"),out port)) port=19292;
        try { Process.Start(new ProcessStartInfo("http://127.0.0.1:"+port+"/"){UseShellExecute=true}); }
        catch (Exception ex) { Log(ex.Message); }
    }
    // A scheduled watchdog must respect a deliberate Exit until the next sign-in.
    static string Session() {
        int id = Process.GetCurrentProcess().SessionId;
        var shell = Process.GetProcessesByName("explorer").FirstOrDefault(p => p.SessionId==id);
        return id + "-" + (shell == null ? "" : shell.StartTime.Ticks.ToString());
    }
    static bool SkipScheduled(string[] args) {
        string file = Path.Combine(Root,"exit-session");
        if (!File.Exists(file)) return false;
        if (args.Contains("--scheduled") && File.ReadAllText(file)==Session()) return true;
        File.Delete(file);
        return false;
    }
    [DllImport("user32.dll")] static extern bool DestroyIcon(IntPtr icon);
    static Icon AppIcon() {
        using(var b = new Bitmap(64,64))
        using(var g = Graphics.FromImage(b))
        using(var blue = new SolidBrush(Color.FromArgb(23,132,252)))
        using(var pen = new Pen(Color.White,5)) {
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.FillEllipse(blue,1,1,62,57);
            g.FillPolygon(blue,new[]{new Point(9,37),new Point(8,63),new Point(36,49)});
            pen.StartCap = pen.EndCap = LineCap.Round;
            int[] half={5,12,8,15,5};
            for(int i=0;i<5;i++) g.DrawLine(pen,14+9*i,30-half[i],14+9*i,30+half[i]);
            IntPtr h=b.GetHicon();
            try { using (var icon=Icon.FromHandle(h)) return (Icon)icon.Clone(); }
            finally { DestroyIcon(h); }
        }
    }
    static int RunTray(Release v,string[] args,Version high,UpdateHistory history) {
        Application.EnableVisualStyles();
        using (var tray = new Tray(v,args,high,history)) {
            Application.Run(tray);
            return tray.Result;
        }
    }
    sealed class Tray : ApplicationContext {
        readonly string[] args;
        readonly Control dispatch = new Control();
        readonly NotifyIcon icon = new NotifyIcon();
        readonly ContextMenuStrip menu = new ContextMenuStrip();
        readonly Timer periodic = new Timer();
        readonly UpdateHistory history;
        readonly Timer startup = new Timer {Interval=45000};
        readonly ToolStripMenuItem status, check, update, rollback, login, exit;
        readonly JavaScriptSerializer json = new JavaScriptSerializer();
        Release active, pending, fallback;
        Version high, latest;
        string message="正在启动";
        Process child;
        bool ready, working, closing, first=true, switching, stopped;
        internal int Result;
        const string RunKey=@"Software\Microsoft\Windows\CurrentVersion\Run";
        internal Tray(Release v,string[] options,Version limit,UpdateHistory checks) {
            args=options; active=v; high=limit; history=checks;
            if (history.SuccessUtcMs > 0) latest=new Version(history.LatestVersion);
            dispatch.CreateControl();
            var handle=dispatch.Handle;
            icon.Icon=AppIcon();
            menu.Font=SystemFonts.MenuFont;
            Add("打开工作台",OpenPage).Font=new Font(menu.Font,FontStyle.Bold);
            status=Add(message,()=>{}); status.Enabled=false;
            menu.Items.Add(new ToolStripSeparator());
            check=Add("检查更新",()=>Check(false,true));
            update=Add("立即更新",()=>Check(true,true));
            rollback=Add("回退版本",Rollback);
            menu.Items.Add(new ToolStripSeparator());
            login=Add("登录时自动启动",()=>AutoStart(!login.Checked));
            exit=Add("退出 LingoSpeak",Quit);
            menu.Opening+=(s,e)=>AutoStart(null);
            icon.ContextMenuStrip=menu;
            icon.DoubleClick+=(s,e)=>OpenPage();
            icon.Visible=true;
            periodic.Tick+=(s,e)=>{ periodic.Stop(); Check(true,false); };
            startup.Tick+=(s,e)=>{
                startup.Stop();
                if (!ready && child!=null && !child.HasExited) child.Kill();
            };
            StartChild();
        }
        ToolStripMenuItem Add(string label,Action handler) {
            var m=new ToolStripMenuItem(label);
            m.Click+=(s,e)=>handler();
            menu.Items.Add(m);
            return m;
        }
        void AutoStart(bool? enable) {
            try {
                if (args.Contains("--managed")) {
                    dynamic service=Activator.CreateInstance(Type.GetTypeFromProgID("Schedule.Service"));
                    service.Connect();
                    dynamic job=service.GetFolder(@"\").GetTask("LingoSpeakWeb");
                    if (!String.Equals((string)job.Definition.Actions.Item(1).Path,Exe,StringComparison.OrdinalIgnoreCase))
                        throw new InvalidOperationException("启动任务路径不同");
                    if (enable.HasValue) job.Enabled=enable.Value;
                    login.Checked=(bool)job.Enabled;
                } else {
                    using(var key=Registry.CurrentUser.CreateSubKey(RunKey)) {
                        string cmd="\""+Exe+"\" --scheduled --no-browser"+
                            (args.Contains("--portable")?" --portable":"")+(args.Contains("--lan")?" --lan":"");
                        if (enable==true) key.SetValue("LingoSpeak",cmd);
                        if (enable==false && (string)key.GetValue("LingoSpeak")==cmd) key.DeleteValue("LingoSpeak",false);
                        login.Checked=(string)key.GetValue("LingoSpeak")==cmd;
                    }
                }
            } catch(Exception ex) { Log("登录启动设置："+ex.Message); if(enable.HasValue) Tip("无法修改登录启动，请检查权限"); }
        }
        void Tip(string text) {
            icon.ShowBalloonTip(4000,"LingoSpeak",text,ToolTipIcon.Info);
        }
        void Post(Action action) {
            try { if (!stopped) dispatch.BeginInvoke(action); }
            catch (InvalidOperationException) {}
        }
        void Send(string line) {
            if (!ready || child==null || child.HasExited) return;
            try { child.StandardInput.WriteLine(line); child.StandardInput.Flush(); }
            catch (IOException ex) { Log(ex.Message); }
        }
        Release PreviousRelease() {
            if (!File.Exists(Previous)) return null;
            try {
                var old=new Release(File.ReadAllBytes(Previous));
                return old.Number<active.Number && old.Number>=new Version(1,1,0) ? old : null;
            } catch(Exception ex) { Log(ex.Message); return null; }
        }
        void Show(string text) {
            message=text;
            bool free=ready && !working && pending==null && !closing;
            bool automatic=!args.Contains("--offline");
            string next=automatic && history.AttemptUtcMs>0
                ? UpdateHistory.LocalTime(history.AttemptUtcMs+UpdateHistory.PeriodMs) : "";
            var old=PreviousRelease();
            string title="LingoSpeak "+active.Number;
            status.Text=title+" · "+message+(free && next!="" ? " · 下次更新 "+next.Substring(11,5) : "");
            icon.Text=status.Text.Substring(0,Math.Min(status.Text.Length,63));
            check.Enabled=free;
            update.Enabled=free && latest!=null && latest>active.Number;
            rollback.Enabled=free && old!=null;
            rollback.Text=old==null?"回退版本":"回退到 "+old.Number;
            exit.Enabled=free;
            string data=json.Serialize(new {
                version=active.Number.ToString(), latest=latest==null?"":latest.ToString(),
                previous=old==null?"":old.Number.ToString(), last_check=UpdateHistory.LocalTime(history.SuccessUtcMs),
                last_attempt=UpdateHistory.LocalTime(history.AttemptUtcMs), next_check=next,
                message=message,
                pending=pending==null?"":pending.Number.ToString(), busy=!free,
                available=latest!=null && latest>active.Number,
                interval=UpdateHistory.PeriodMs/60000, automatic=automatic
            });
            Send("state "+Convert.ToBase64String(Utf8.GetBytes(data)));
            Log(status.Text);
        }
        void StartChild() {
            ready=false; switching=false;
            Show("正在启动");
            var p=new Process { StartInfo=Child(active, " --tray --no-browser"+(args.Contains("--lan")?" --lan":"")),
                                EnableRaisingEvents=true };
            child=p;
            p.OutputDataReceived+=(s,e)=>{
                if(e.Data==null) return;
                if(e.Data.StartsWith("@ls:",StringComparison.Ordinal))
                    Post(()=>{if(child==p) Receive(e.Data.Substring(4));});
                else Log(e.Data);
            };
            p.ErrorDataReceived+=(s,e)=>Log(e.Data);
            p.Exited+=(s,e)=>Post(()=>{if(p==child) EndChild(p.ExitCode);});
            try {
                p.Start(); p.BeginOutputReadLine(); p.BeginErrorReadLine(); startup.Start();
            } catch(Exception ex) { Log(ex.Message); EndChild(1); }
        }
        void Receive(string cmd) {
            switch(cmd) {
                case "ready":
                    startup.Stop(); ready=true; fallback=null;
                    Show(history.AttemptUtcMs>history.SuccessUtcMs ? "检查未完成" :
                         latest==null ? "后台已就绪" :
                         latest>active.Number ? "可更新至 "+latest : "已是最新版本");
                    if(first && args.Contains("--open") && !args.Contains("--no-browser")) OpenPage();
                    ScheduleCheck();
                    first=false;
                    break;
                case "busy":
                    switching=false;
                    if(closing) { closing=false; Show("有任务运行，暂未退出"); Tip(message); ScheduleCheck(); }
                    if(pending!=null) Show("等待任务结束后更新");
                    break;
                case "deferred":
                    switching=false; pending=null;
                    Show("无法确认任务状态，保留当前版本");
                    ScheduleCheck();
                    break;
                case "check": Check(false,true); break;
                case "apply": Check(true,true); break;
                case "rollback": Rollback(); break;
            }
        }
        void ScheduleCheck() {
            periodic.Stop();
            if (args.Contains("--offline") || !ready || working || pending!=null || closing || stopped) return;
            periodic.Interval=Math.Max(1,history.Remaining(UpdateHistory.Now));
            periodic.Start();
        }
        async void Check(bool apply,bool manual) {
            if(working || pending!=null || closing || !ready) return;
            periodic.Stop();
            if(!history.Begin(manual,UpdateHistory.Now)) { ScheduleCheck(); return; }
            working=true;
            Show("正在检查更新");
            bool preparing=false;
            try {
                var found=await Task.Run(()=>Latest());
                latest=found.Number;
                history.Verified(latest);
                if(found.Number > (manual?active.Number:high)) {
                    if(apply) { preparing=true; await Stage(found,false); return; }
                    message="可更新至 "+found.Number;
                } else message=found.Number>active.Number?"已跳过回退的版本":"已是最新版本";
            } catch(Exception ex) {
                Log(ex.Message);
                message=preparing?"更新未完成":"检查失败";
            } finally {
                working=false;
                Show(message);
                ScheduleCheck();
                if(manual) Tip(message);
            }
        }
        async Task Stage(Release target,bool offline) {
            Show("正在准备 "+target.Number);
            await Task.Run(()=>Prepare(target,offline));
            pending=target; switching=true;
            Show("正在确认任务状态"); Send("switch");
        }
        async void Rollback() {
            if(working || pending!=null || closing || !ready) return;
            var before=PreviousRelease();
            if(before==null) return;
            if(MessageBox.Show("回退到 "+before.Number+"？本地进度会保留。","LingoSpeak",
                    MessageBoxButtons.OKCancel,MessageBoxIcon.Question)!=DialogResult.OK) return;
            working=true;
            try {await Stage(before,true);}
            catch(Exception ex) {Log(ex.Message); message="回退未完成"; Tip(message);}
            finally {working=false; Show(message); ScheduleCheck();}
        }
        void Quit() {
            if(!ready || working || switching || pending!=null) return;
            closing=true; Show("正在确认任务状态"); Send("stop");
        }
        void EndChild(int code) {
            startup.Stop(); ready=false;
            child.Dispose(); child=null;
            if(code==42 && closing) {
                if(args.Contains("--managed")) File.WriteAllText(Path.Combine(Root,"exit-session"),Session());
                ExitThread(); return;
            }
            if(code==42 && pending!=null) {
                try {
                    CheckApp(pending);
                    Commit(pending);
                    fallback=active; active=pending;
                    if (active.Number>high) high=active.Number;
                    Log("切换到 "+active.Number);
                } catch(Exception ex) {Log(ex.Message); Tip("更新失败，恢复当前版本");}
                pending=null; StartChild(); return;
            }
            if(fallback!=null) {
                Log("新后台启动失败，恢复 "+fallback.Number);
                active=fallback; fallback=null;
                Commit(active); StartChild(); return;
            }
            Log("后台退出，代码 "+code);
            Result=1;
            if(!args.Contains("--scheduled")) MessageBox.Show("后台启动失败或已退出，请查看 launcher.log。","LingoSpeak");
            ExitThread();
        }
        protected override void Dispose(bool disposing) {
            if(disposing && !stopped) {
                stopped=true;
                periodic.Dispose(); startup.Dispose();
                Icon image=icon.Icon;
                icon.Visible=false; icon.Dispose();
                if(image!=null) image.Dispose();
                menu.Dispose(); dispatch.Dispose();
                if(child!=null) child.Dispose();
            }
            base.Dispose(disposing);
        }
    }
}
