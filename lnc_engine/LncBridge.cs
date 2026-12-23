using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using System.Collections.Generic;
using System.Globalization;

class LncBridge
{
    [StructLayout(LayoutKind.Sequential)]
    public struct ScifConfig
    {
        public int field0;
        public int field1;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 14)]
        public int[] reserved;
    }

    [StructLayout(LayoutKind.Sequential, Pack = 1, Size = 44)]
    public struct LncFileRecord
    {
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 32)]
        public byte[] nameBytes;
        public uint fileSize;
        public ushort year;
        public byte month;
        public byte day;
        public byte hour;
        public byte minute;
        public byte second;
        public byte attr;

        public string GetName()
        {
            if (nameBytes == null) return "";
            int len = 0;
            while (len < nameBytes.Length && nameBytes[len] != 0) len++;
            return Encoding.Default.GetString(nameBytes, 0, len);
        }

        public string GetDate()
        {
            return string.Format("{0:D4}/{1:D2}/{2:D2} {3:D2}:{4:D2}:{5:D2}", year, month, day, hour, minute, second);
        }
    }

    [DllImport("scif_dll.dll", CallingConvention = CallingConvention.StdCall)]
    public static extern int scif_Init(ref ScifConfig cfg, int msgId, string pwdHash);

    [DllImport("scif_dll.dll", CallingConvention = CallingConvention.StdCall)]
    public static extern int scif_LocalConnectIP(byte mode, string ip);

    [DllImport("scif_dll.dll", CallingConvention = CallingConvention.StdCall)]
    public static extern int scif_GetTalkMsg(byte mode, byte msgType);

    [DllImport("scif_dll.dll", CallingConvention = CallingConvention.StdCall)]
    public static extern int scif_FtpGetFileList2(byte mode, string remoteFolder, string mask, string pwd);

    [DllImport("scif_dll.dll", CallingConvention = CallingConvention.StdCall)]
    public static extern int scif_FtpCheckDone(out byte status1, out byte status2);

    [DllImport("scif_dll.dll", CallingConvention = CallingConvention.Cdecl)]
    public static extern int scif_FtpReadFileCount();

    [DllImport("scif_dll.dll", CallingConvention = CallingConvention.StdCall)]
    public static extern int scif_FtpReadFile(short index, out LncFileRecord record);

    [DllImport("scif_dll.dll", CallingConvention = CallingConvention.StdCall)]
    public static extern int scif_FtpUploadFile2(byte mode, string remoteFolder, string remoteFileName, string localFullPath);

    [DllImport("scif_dll.dll", CallingConvention = CallingConvention.StdCall)]
    public static extern int scif_FtpDownloadFile2(byte mode, string remoteFolder, string remoteFileName, string localFullPath);

    [DllImport("scif_dll.dll", CallingConvention = CallingConvention.StdCall)]
    public static extern int scif_FtpDeleteFile2(byte mode, string remoteFolder, string remoteFileName);

    [DllImport("scif_dll.dll", CallingConvention = CallingConvention.StdCall)]
    public static extern int scif_FtpMakeDir(byte mode, string dirPath);

    [DllImport("scif_dll.dll", CallingConvention = CallingConvention.StdCall)]
    public static extern int scif_Disconnect(byte mode);

    [DllImport("scif_dll.dll", CallingConvention = CallingConvention.Cdecl)]
    public static extern int scif_Destroy();

    const string PWD_HASH = "79A08F845B1BCADC25EF0B396062EE91C06EB78EFFE16A7A";
    const byte LNC_MODE = 25; // 0x19: LNC NC Files Mode
    const string DEFAULT_FOLDER = "ncfiles_0";
    const int LNC_MAX_PATH_BYTES = 31; // scif_dll.dll 0x8e99..0x8eb9 is 32 bytes (31 chars + null)
    const int LNC_MAX_NAME_BYTES = 31;

    static string ToAsciiSafe(string input, bool allowSpaces = true)
    {
        if (string.IsNullOrEmpty(input)) return "";
        string replaced = input.Replace('đ', 'd').Replace('Đ', 'D');
        string norm = replaced.Normalize(NormalizationForm.FormD);
        StringBuilder sb = new StringBuilder();
        foreach (char c in norm)
        {
            if (CharUnicodeInfo.GetUnicodeCategory(c) == UnicodeCategory.NonSpacingMark)
                continue;
            char ch = c;
            if (ch == '/' || ch == '\\' || ch == ':' || ch == '*' || ch == '?' ||
                ch == '"' || ch == '<' || ch == '>' || ch == '|')
            {
                ch = '_';
            }
            if (ch >= 0x20 && ch <= 0x7E)
            {
                if (!allowSpaces && ch == ' ') ch = '_';
                sb.Append(ch);
            }
        }
        string result = sb.ToString().Trim();
        while (result.Contains("  ")) result = result.Replace("  ", " ");
        return result;
    }

    static string ShortenSegment(string rawSegment, int maxLen, HashSet<string> usedSegments = null)
    {
        if (maxLen < 1) maxLen = 1;
        string clean = ToAsciiSafe(rawSegment).Trim('.');
        if (string.IsNullOrEmpty(clean)) clean = "DIR";

        string candidate;
        if (clean.Length <= maxLen)
        {
            candidate = clean;
        }
        else if (maxLen <= 5)
        {
            candidate = clean.Substring(0, maxLen).TrimEnd();
        }
        else
        {
            int tailLen = Math.Min(8, Math.Max(3, maxLen / 3));
            string tail = clean.Substring(clean.Length - tailLen).TrimStart('_', ' ');
            if (string.IsNullOrEmpty(tail))
                tail = clean.Substring(clean.Length - tailLen);
            int headLen = maxLen - tail.Length - 1;
            if (headLen < 2)
            {
                candidate = clean.Substring(0, maxLen).TrimEnd();
            }
            else
            {
                string head = clean.Substring(0, headLen).TrimEnd('_', ' ');
                if (string.IsNullOrEmpty(head)) head = clean.Substring(0, headLen);
                candidate = head + "~" + tail;
                if (candidate.Length > maxLen)
                    candidate = candidate.Substring(0, maxLen);
            }
        }

        if (usedSegments == null) return candidate;

        string unique = candidate;
        int idx = 2;
        while (usedSegments.Contains(unique))
        {
            string suf = "_" + idx;
            int keep = Math.Max(1, maxLen - suf.Length);
            string baseStr = candidate.Length > keep ? candidate.Substring(0, keep).TrimEnd() : candidate;
            unique = baseStr + suf;
            idx++;
        }
        usedSegments.Add(unique);
        return unique;
    }

    static string NormalizeLncFileName(string rawName, int maxBytes = LNC_MAX_NAME_BYTES, HashSet<string> usedNames = null)
    {
        string ascii = ToAsciiSafe(rawName);
        if (string.IsNullOrEmpty(ascii)) ascii = "file.nc";

        string ext = "";
        int dotIdx = ascii.LastIndexOf('.');
        if (dotIdx > 0 && ascii.Length - dotIdx <= 8)
        {
            ext = ascii.Substring(dotIdx);
        }
        string stem = ext.Length > 0 ? ascii.Substring(0, ascii.Length - ext.Length) : ascii;
        if (string.IsNullOrEmpty(stem)) stem = "file";

        int maxStem = Math.Max(2, maxBytes - ext.Length);

        Func<string, int, string> shrinkStem = (s, limit) =>
        {
            if (s.Length <= limit) return s;
            if (limit <= 5) return s.Substring(0, limit).TrimEnd();
            int tailLen = Math.Min(10, Math.Max(4, limit / 3));
            string tail = s.Substring(s.Length - tailLen).TrimStart('_', ' ');
            if (string.IsNullOrEmpty(tail)) tail = s.Substring(s.Length - tailLen);
            int headLen = limit - tail.Length - 1;
            if (headLen < 2) return s.Substring(0, limit).TrimEnd();
            string head = s.Substring(0, headLen).TrimEnd('_', ' ');
            if (string.IsNullOrEmpty(head)) head = s.Substring(0, headLen);
            string combined = head + "~" + tail;
            return combined.Length > limit ? combined.Substring(0, limit) : combined;
        };

        string candidate = shrinkStem(stem, maxStem) + ext;
        if (usedNames == null) return candidate;

        string unique = candidate;
        int idx = 2;
        while (usedNames.Contains(unique))
        {
            string suf = "_" + idx;
            int availStem = Math.Max(1, maxStem - suf.Length);
            unique = shrinkStem(stem, availStem) + suf + ext;
            idx++;
        }
        usedNames.Add(unique);
        return unique;
    }

    static bool NeedsTempAsciiCopy(string fullPath)
    {
        if (string.IsNullOrEmpty(fullPath)) return false;
        if (fullPath.Length > 240) return true;
        foreach (char c in fullPath)
        {
            if (c < 0x20 || c > 0x7E) return true;
        }
        return false;
    }

    static string NormalizeRemoteFolder(string folder)
    {
        if (string.IsNullOrEmpty(folder)) return DEFAULT_FOLDER;
        string f = folder.Trim().Replace('\\', '/');
        if (f == "/" || f == "\\" || f == "GCode" || f == "ncfiles_0" || f.Contains("GCode (ncfiles_0)"))
        {
            return DEFAULT_FOLDER;
        }
        string clean = f.TrimStart('/');
        if (string.IsNullOrEmpty(clean) || clean == "ncfiles_0") return DEFAULT_FOLDER;
        if (!clean.StartsWith("ncfiles_0/"))
        {
            if (clean.StartsWith("ncfiles_0"))
                clean = "ncfiles_0/" + clean.Substring("ncfiles_0".Length).TrimStart('/');
            else
                clean = "ncfiles_0/" + clean;
        }
        return clean.TrimEnd('/');
    }

    static Dictionary<string, string> LoadNameMap(string path)
    {
        var map = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        if (string.IsNullOrEmpty(path) || !File.Exists(path)) return map;
        foreach (string line in File.ReadAllLines(path, Encoding.UTF8))
        {
            if (string.IsNullOrEmpty(line)) continue;
            int tab = line.IndexOf('\t');
            if (tab <= 0) continue;
            string k = line.Substring(0, tab).Trim();
            string v = line.Substring(tab + 1).Trim();
            if (!string.IsNullOrEmpty(k) && !string.IsNullOrEmpty(v))
                map[k] = v;
        }
        return map;
    }

    static bool IsPrintableAscii(string s)
    {
        if (string.IsNullOrEmpty(s)) return false;
        foreach (char ch in s)
        {
            if (ch < 0x20 || ch > 0x7E) return false;
        }
        return true;
    }

    static void ParseUploadFlags(string[] args, int startIdx, out bool autoShorten, out Dictionary<string, string> nameMap)
    {
        autoShorten = false;
        nameMap = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        for (int i = startIdx; i < args.Length; i++)
        {
            string a = args[i] ?? "";
            if (a.Equals("--auto-shorten", StringComparison.OrdinalIgnoreCase))
            {
                autoShorten = true;
            }
            else if (a.StartsWith("--name-map=", StringComparison.OrdinalIgnoreCase))
            {
                string mapPath = a.Substring("--name-map=".Length).Trim('"');
                var loaded = LoadNameMap(mapPath);
                foreach (var kv in loaded) nameMap[kv.Key] = kv.Value;
            }
        }
    }

    static bool EnsureRemoteDir(string remoteFolder)
    {
        byte s1, s2;
        return EnsureRemoteDir(remoteFolder, out s1, out s2);
    }

    static bool EnsureRemoteDir(string remoteFolder, out byte lastS1, out byte lastS2)
    {
        lastS1 = 0; lastS2 = 2;
        if (string.IsNullOrEmpty(remoteFolder) || remoteFolder == DEFAULT_FOLDER)
            return true;

        try
        {
            string[] parts = remoteFolder.Split(new char[] { '/', '\\' }, StringSplitOptions.RemoveEmptyEntries);
            string cur = parts[0];
            for (int i = 1; i < parts.Length; i++)
            {
                cur += "/" + parts[i];
                if (cur.Length > LNC_MAX_PATH_BYTES)
                {
                    lastS1 = 30;
                    lastS2 = 15;
                    return false;
                }

                bool dirOk = false;
                for (int retry = 0; retry < 2; retry++)
                {
                    byte d1, d2;
                    int waitDone = 0;
                    while (scif_FtpCheckDone(out d1, out d2) == 1 && waitDone < 2000)
                    {
                        Application.DoEvents();
                        Thread.Sleep(20);
                        waitDone += 20;
                    }

                    int mkRes = scif_FtpMakeDir(LNC_MODE, cur);
                    if (mkRes == 0)
                    {
                        Thread.Sleep(80);
                        continue;
                    }

                    int waited = 0;
                    lastS1 = 0; lastS2 = 0;
                    while (waited < 4000)
                    {
                        Application.DoEvents();
                        Thread.Sleep(25);
                        waited += 25;
                        if (scif_FtpCheckDone(out lastS1, out lastS2) != 0) break;
                    }

                    if (lastS2 == 2)
                    {
                        dirOk = true;
                        break;
                    }
                    if (lastS2 == 15) break; // LNC rejected path (too long or invalid)
                    Thread.Sleep(80);
                }

                if (!dirOk) return false;
            }
            return true;
        }
        catch
        {
            return false;
        }
    }

    static List<LncFileRecord> ListRemoteRecords(string remoteFolder, out bool listOk)
    {
        listOk = false;
        List<LncFileRecord> items = new List<LncFileRecord>();
        byte d1, d2;
        int waitDone = 0;
        while (scif_FtpCheckDone(out d1, out d2) == 1 && waitDone < 2000)
        {
            Application.DoEvents();
            Thread.Sleep(20);
            waitDone += 20;
        }

        if (scif_FtpGetFileList2(LNC_MODE, remoteFolder, "", "") == 0)
            return items;

        byte s1 = 0, s2 = 0;
        int waited = 0;
        while (waited < 5000)
        {
            Application.DoEvents();
            Thread.Sleep(25);
            waited += 25;
            if (scif_FtpCheckDone(out s1, out s2) != 0) break;
        }

        if (s2 != 2) return items;
        listOk = true;
        int count = scif_FtpReadFileCount();
        for (short i = 0; i < count; i++)
        {
            LncFileRecord rec;
            if (scif_FtpReadFile(i, out rec) == 1)
                items.Add(rec);
        }
        return items;
    }

    static bool InitAndConnect(string ip, int timeoutMs = 6000)
    {
        int maxAttempts = 3;
        int perAttempt = Math.Max(2000, timeoutMs / maxAttempts);

        for (int attempt = 1; attempt <= maxAttempts; attempt++)
        {
            try
            {
                ScifConfig cfg = new ScifConfig();
                cfg.field0 = 1;
                cfg.field1 = 3;
                cfg.reserved = new int[14];

                scif_Init(ref cfg, 0x457, PWD_HASH);
                scif_LocalConnectIP(0, ip);

                int waited = 0;
                while (waited < perAttempt)
                {
                    Application.DoEvents();
                    Thread.Sleep(40);
                    waited += 40;
                    int talk = scif_GetTalkMsg(0, 2);
                    if (talk == 3)
                    {
                        return true;
                    }
                }
            }
            catch { }

            // Nếu chưa kết nối được (ví dụ do máy CNC đang bận giải phóng socket vừa dùng), dọn dẹp và thử lại ngay
            if (attempt < maxAttempts)
            {
                Cleanup();
                Thread.Sleep(200);
            }
        }
        return false;
    }

    static void Cleanup()
    {
        try
        {
            scif_Disconnect(0);
            scif_Destroy();
        }
        catch { }
    }

    static bool DeleteSingleFile(string remoteFolder, string fileName, out byte s1, out byte s2)
    {
        s1 = 0; s2 = 0;
        if (string.IsNullOrEmpty(fileName)) return false;

        for (int retry = 0; retry < 3; retry++)
        {
            byte d1, d2;
            int waitDone = 0;
            while (scif_FtpCheckDone(out d1, out d2) == 1 && waitDone < 3000)
            {
                Application.DoEvents();
                Thread.Sleep(20);
                waitDone += 20;
            }

            int delRes = scif_FtpDeleteFile2(LNC_MODE, remoteFolder, fileName);
            if (delRes == 0)
            {
                Thread.Sleep(80 + retry * 50);
                continue;
            }

            int waited = 0;
            while (waited < 6000)
            {
                Application.DoEvents();
                Thread.Sleep(20);
                waited += 20;
                if (scif_FtpCheckDone(out s1, out s2) != 0) break;
            }

            if (s2 == 2) return true;
            if (s2 == 15) return false; // Khong ton tai hoac ten vuot gioi han
            Thread.Sleep(80 + retry * 50);
        }
        return false;
    }

    static bool UploadSingleFile(string remoteFolder, string localFilePath, string remoteFileName,
        HashSet<string> existingFilesInDir, out byte s1, out byte s2)
    {
        s1 = 0; s2 = 0;
        if (!File.Exists(localFilePath)) return false;

        string targetName = string.IsNullOrEmpty(remoteFileName)
            ? NormalizeLncFileName(Path.GetFileName(localFilePath))
            : remoteFileName;

        string fullPath = Path.GetFullPath(localFilePath);
        string uploadSourcePath = fullPath;
        string tempAsciiCopy = null;

        try
        {
            if (NeedsTempAsciiCopy(fullPath))
            {
                tempAsciiCopy = Path.Combine(
                    Path.GetTempPath(),
                    "lnc_up_" + Guid.NewGuid().ToString("N").Substring(0, 10) + ".tmp"
                );
                File.Copy(fullPath, tempAsciiCopy, true);
                uploadSourcePath = tempAsciiCopy;
            }

            // Chi xoa tep cu neu tep do thuc su da ton tai trong thu muc dich tren CNC
            bool shouldDeleteOld = (existingFilesInDir == null) || existingFilesInDir.Contains(targetName);
            if (shouldDeleteOld)
            {
                byte delS1, delS2;
                if (DeleteSingleFile(remoteFolder, targetName, out delS1, out delS2))
                {
                    Thread.Sleep(40); // Cho he thong CNC giai phong file handle cu
                }
            }

            for (int retry = 0; retry < 3; retry++)
            {
                byte d1, d2;
                int waitDone = 0;
                while (scif_FtpCheckDone(out d1, out d2) == 1 && waitDone < 3000)
                {
                    Application.DoEvents();
                    Thread.Sleep(20);
                    waitDone += 20;
                }

                int upRes = scif_FtpUploadFile2(LNC_MODE, remoteFolder, targetName, uploadSourcePath);
                if (upRes == 0)
                {
                    Thread.Sleep(100 + retry * 50);
                    continue;
                }

                int waited = 0;
                while (waited < 120000)
                {
                    Application.DoEvents();
                    Thread.Sleep(25);
                    waited += 25;
                    if (scif_FtpCheckDone(out s1, out s2) != 0) break;
                }

                if (s2 == 2) return true;
                if (s2 == 15) break; // Loi path/ten khong hop le, khong can retry vo ich
                Thread.Sleep(150 + retry * 50);
            }
            return false;
        }
        finally
        {
            if (!string.IsNullOrEmpty(tempAsciiCopy))
            {
                try { if (File.Exists(tempAsciiCopy)) File.Delete(tempAsciiCopy); }
                catch { }
            }
        }
    }

    static bool IsRecordFolder(string name)
    {
        if (string.IsNullOrEmpty(name)) return false;
        bool hasFileExt = name.EndsWith(".nc", StringComparison.OrdinalIgnoreCase) ||
                          name.EndsWith(".tap", StringComparison.OrdinalIgnoreCase) ||
                          name.EndsWith(".gcode", StringComparison.OrdinalIgnoreCase) ||
                          name.EndsWith(".txt", StringComparison.OrdinalIgnoreCase) ||
                          name.EndsWith(".cnc", StringComparison.OrdinalIgnoreCase);
        return !hasFileExt && (name.StartsWith("/") || name.StartsWith("\\"));
    }

    static void ClearDirectoryContents(string targetFolder)
    {
        bool listOk;
        List<LncFileRecord> items = ListRemoteRecords(targetFolder, out listOk);
        if (!listOk || items.Count == 0) return;

        foreach (var rec in items)
        {
            string name = rec.GetName().Trim();
            if (string.IsNullOrEmpty(name)) continue;
            string cleanItemName = name.TrimStart('/', '\\');
            if (IsRecordFolder(name))
            {
                int df = 0, dd = 0;
                DeleteDirectoryRecursive(targetFolder + "/" + cleanItemName, ref df, ref dd);
            }
            else
            {
                byte fs1, fs2;
                DeleteSingleFile(targetFolder, cleanItemName, out fs1, out fs2);
            }
        }
    }

    static bool DeleteDirectoryRecursive(string targetFolder, ref int deletedFiles, ref int deletedFolders)
    {
        if (string.IsNullOrEmpty(targetFolder) || targetFolder == DEFAULT_FOLDER || targetFolder == "ncfiles_0")
        {
            return false;
        }

        byte d1, d2;
        int waitDone = 0;
        while (scif_FtpCheckDone(out d1, out d2) == 1 && waitDone < 2000)
        {
            Application.DoEvents();
            Thread.Sleep(20);
            waitDone += 20;
        }

        // 1. Quet danh sach toan bo tep va thu muc con ben trong targetFolder
        scif_FtpGetFileList2(LNC_MODE, targetFolder, "", "");
        byte s1 = 0, s2 = 0;
        int waited = 0;
        while (waited < 6000)
        {
            Application.DoEvents();
            Thread.Sleep(20);
            waited += 20;
            int done = scif_FtpCheckDone(out s1, out s2);
            if (done != 0) break;
        }

        if (s2 == 2)
        {
            int count = scif_FtpReadFileCount();
            List<LncFileRecord> items = new List<LncFileRecord>();
            for (short i = 0; i < count; i++)
            {
                LncFileRecord rec;
                if (scif_FtpReadFile(i, out rec) == 1)
                {
                    items.Add(rec);
                }
            }

            // Xoa toan bo file va thu muc con
            foreach (var rec in items)
            {
                string name = rec.GetName().Trim();
                if (string.IsNullOrEmpty(name)) continue;

                bool isSubDir = IsRecordFolder(name);
                string cleanItemName = name.TrimStart('/', '\\');

                if (isSubDir)
                {
                    DeleteDirectoryRecursive(targetFolder + "/" + cleanItemName, ref deletedFiles, ref deletedFolders);
                }
                else
                {
                    byte fs1, fs2;
                    if (DeleteSingleFile(targetFolder, cleanItemName, out fs1, out fs2))
                    {
                        deletedFiles++;
                        Console.WriteLine("{{\"progress\":true,\"deleted_file\":\"{0}\"}}", EscapeJson(cleanItemName));
                    }
                }
            }
        }

        // 2. Cho 150ms cho he thong CNC go bo hoan toan lien ket cac tep con truoc khi xoa thu muc cha
        Thread.Sleep(150);

        int slashIdx = targetFolder.LastIndexOf('/');
        string parent = slashIdx > 0 ? targetFolder.Substring(0, slashIdx) : DEFAULT_FOLDER;
        string dirName = slashIdx > 0 ? targetFolder.Substring(slashIdx + 1) : targetFolder;

        bool dirDeleted = false;
        for (int retry = 0; retry < 3; retry++)
        {
            Thread.Sleep(100 + retry * 100);
            byte ds1, ds2;
            if (DeleteSingleFile(parent, dirName, out ds1, out ds2))
            {
                dirDeleted = true;
                deletedFolders++;
                Console.WriteLine("{{\"progress\":true,\"deleted_folder\":\"{0}\"}}", EscapeJson(dirName));
                break;
            }
        }

        return dirDeleted;
    }

    static string EscapeJson(string s)
    {
        if (s == null) return "";
        return s.Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\r", "").Replace("\n", "");
    }

    public static void Main(string[] args)
    {
        try { Console.OutputEncoding = Encoding.UTF8; } catch { }

        if (args.Length == 0)
        {
            Console.WriteLine("{\"success\":false,\"error\":\"Usage: LncBridge <command> [args...]\"}");
            return;
        }

        string cmd = args[0].ToLower();

        try
        {
            if (cmd == "test")
            {
                string ip = args.Length > 1 ? args[1] : "192.168.1.145";
                bool ok = InitAndConnect(ip, 3000);
                int talk = scif_GetTalkMsg(0, 2);
                Cleanup();
                if (ok)
                {
                    Console.WriteLine("{{\"success\":true,\"connected\":true,\"ip\":\"{0}\",\"message\":\"Ket noi thanh cong toi may CNC ({0})\"}}", ip);
                }
                else
                {
                    Console.WriteLine("{{\"success\":false,\"connected\":false,\"ip\":\"{0}\",\"state\":{1},\"error\":\"Khong the ket noi toi may CNC ({0}). May CNC dang tat hoac rut cap mang.\"}}", ip, talk);
                }
            }
            else if (cmd == "list")
            {
                string ip = args.Length > 1 ? args[1] : "192.168.1.145";
                string rawFolder = args.Length > 2 ? args[2] : "";
                string remoteFolder = NormalizeRemoteFolder(rawFolder);

                if (!InitAndConnect(ip, 3500))
                {
                    Cleanup();
                    Console.WriteLine("{{\"success\":false,\"files\":[],\"error\":\"Khong the ket noi may CNC ({0}). Vui long kiem tra nguon may va cap LAN.\"}}", ip);
                    return;
                }

                byte d1, d2;
                int waitDone = 0;
                while (scif_FtpCheckDone(out d1, out d2) == 1 && waitDone < 2000)
                {
                    Application.DoEvents();
                    Thread.Sleep(20);
                    waitDone += 20;
                }

                scif_FtpGetFileList2(LNC_MODE, remoteFolder, "", "");

                byte s1 = 0, s2 = 0;
                int waited = 0;
                while (waited < 6000)
                {
                    Application.DoEvents();
                    Thread.Sleep(50);
                    waited += 50;
                    int done = scif_FtpCheckDone(out s1, out s2);
                    if (done != 0) break;
                }

                if (s2 != 2)
                {
                    Cleanup();
                    Console.WriteLine("{{\"success\":false,\"files\":[],\"error\":\"Khong the lay danh sach tep tu CNC (s1={0}, s2={1})\"}}", s1, s2);
                    return;
                }

                int count = scif_FtpReadFileCount();
                StringBuilder json = new StringBuilder();
                json.Append("{\"success\":true,\"files\":[");

                int validCount = 0;
                for (short i = 0; i < count; i++)
                {
                    LncFileRecord rec;
                    int res = scif_FtpReadFile(i, out rec);
                    if (res != 1) continue;

                    string name = rec.GetName().Trim();
                    if (string.IsNullOrEmpty(name)) continue;

                    string date = rec.GetDate();
                    long size = (long)rec.fileSize;
                    bool isFolder = IsRecordFolder(name);
                    string cleanName = name.TrimStart('/', '\\');

                    if (validCount > 0) json.Append(",");
                    json.AppendFormat("{{\"name\":\"{0}\",\"raw_name\":\"{1}\",\"date\":\"{2}\",\"size\":{3},\"is_folder\":{4}}}",
                        EscapeJson(cleanName), EscapeJson(name), EscapeJson(date), size, isFolder ? "true" : "false");
                    validCount++;
                }
                json.Append("]}");

                Cleanup();
                Console.WriteLine(json.ToString());
            }
            else if (cmd == "upload")
            {
                if (args.Length < 3)
                {
                    Console.WriteLine("{\"success\":false,\"error\":\"Usage: upload <ip> [remoteFolder] <localFilePath>\"}");
                    return;
                }
                string ip = args[1];
                string remoteFolder = args.Length >= 4 ? NormalizeRemoteFolder(args[2]) : DEFAULT_FOLDER;
                string localFilePath = args.Length >= 4 ? args[3] : args[2];

                if (!File.Exists(localFilePath))
                {
                    Console.WriteLine("{{\"success\":false,\"error\":\"File nguon khong ton tai: {0}\"}}", EscapeJson(localFilePath));
                    return;
                }

                string origName = Path.GetFileName(localFilePath);
                bool autoShorten;
                Dictionary<string, string> nameMap;
                ParseUploadFlags(args, args.Length >= 4 ? 4 : 3, out autoShorten, out nameMap);
                string mappedFile;
                string targetName;
                if (nameMap.TryGetValue("FILE", out mappedFile) && IsPrintableAscii(mappedFile) && Encoding.UTF8.GetByteCount(mappedFile) <= LNC_MAX_NAME_BYTES)
                {
                    targetName = mappedFile;
                }
                else
                {
                    targetName = NormalizeLncFileName(origName);
                }

                if (!InitAndConnect(ip, 3500))
                {
                    Cleanup();
                    Console.WriteLine("{{\"success\":false,\"error\":\"Khong the ket noi may CNC ({0})\"}}", ip);
                    return;
                }

                bool dirReady = true;
                byte mkS1 = 0, mkS2 = 2;
                if (remoteFolder != DEFAULT_FOLDER)
                {
                    bool alreadyExists;
                    ListRemoteRecords(remoteFolder, out alreadyExists);
                    if (!alreadyExists)
                    {
                        dirReady = EnsureRemoteDir(remoteFolder, out mkS1, out mkS2);
                    }
                }
                if (!dirReady)
                {
                    Cleanup();
                    Console.WriteLine("{{\"success\":false,\"error\":\"Khong the tao thu muc '{0}' tren CNC (s1={1}, s2={2})\"}}",
                        EscapeJson(remoteFolder), mkS1, mkS2);
                    return;
                }

                byte s1, s2;
                bool ok = UploadSingleFile(remoteFolder, localFilePath, targetName, null, out s1, out s2);
                Cleanup();

                if (ok)
                {
                    Console.WriteLine("{{\"success\":true,\"remote_name\":\"{0}\",\"renamed\":{1},\"message\":\"Nap file '{0}' sang may CNC thanh cong!\"}}",
                        EscapeJson(targetName), targetName != origName ? "true" : "false");
                }
                else
                {
                    Console.WriteLine("{{\"success\":false,\"error\":\"Loi khi nap file '{0}' sang CNC (status={1}, s2={2})\"}}",
                        EscapeJson(targetName), s1, s2);
                }
            }
            else if (cmd == "upload_folder")
            {
                if (args.Length < 4)
                {
                    Console.WriteLine("{\"success\":false,\"error\":\"Usage: upload_folder <ip> <remoteFolder> <localFolderPath>\"}");
                    return;
                }
                string ip = args[1];
                string rawRemoteFolder = NormalizeRemoteFolder(args[2]);
                string localFolderPath = args[3];

                if (!Directory.Exists(localFolderPath))
                {
                    Console.WriteLine("{{\"success\":false,\"error\":\"Thu muc nguon khong ton tai: {0}\"}}", EscapeJson(localFolderPath));
                    return;
                }

                string[] localFiles = Directory.GetFiles(localFolderPath, "*.*", SearchOption.AllDirectories);
                if (localFiles.Length == 0)
                {
                    Console.WriteLine("{\"success\":true,\"uploaded\":0,\"total\":0,\"failed\":0,\"bytes\":0,\"message\":\"Thu muc rong.\"}");
                    return;
                }

                bool autoShorten;
                Dictionary<string, string> nameMap;
                ParseUploadFlags(args, 4, out autoShorten, out nameMap);

                // Tach thu muc cha tren CNC va ten thu muc dich
                int lastSlash = rawRemoteFolder.LastIndexOf('/');
                string baseParent = lastSlash > 0 ? rawRemoteFolder.Substring(0, lastSlash) : DEFAULT_FOLDER;
                string rawDestName = lastSlash > 0 ? rawRemoteFolder.Substring(lastSlash + 1) : Path.GetFileName(localFolderPath.TrimEnd('\\', '/'));
                string mappedRoot;
                if (nameMap.TryGetValue("ROOT", out mappedRoot) && !string.IsNullOrEmpty(mappedRoot))
                {
                    rawDestName = mappedRoot;
                }
                string remoteFolder = baseParent + "/" + rawDestName;

                bool destNonAscii = !IsPrintableAscii(rawDestName);
                if (destNonAscii || Encoding.UTF8.GetByteCount(remoteFolder) > LNC_MAX_PATH_BYTES)
                {
                    if (!autoShorten)
                    {
                        Console.WriteLine("{{\"success\":false,\"code\":\"PATH_TOO_LONG\",\"error\":\"Ten thu muc '{0}' vuot gioi han 31 byte ASCII cua scif_dll.dll (khong tu dong rut gon).\"}}",
                            EscapeJson(remoteFolder));
                        return;
                    }
                    int availRoot = LNC_MAX_PATH_BYTES - baseParent.Length - 1;
                    if (availRoot < 1)
                    {
                        Console.WriteLine("{{\"success\":false,\"code\":\"PATH_TOO_LONG\",\"error\":\"Thu muc '{0}' tren CNC da dat gioi han 31 ky tu, vui long quay ve '/' truoc khi nap thu muc moi.\"}}",
                            EscapeJson(baseParent));
                        return;
                    }
                    rawDestName = ShortenSegment(rawDestName, availRoot);
                    remoteFolder = baseParent + "/" + rawDestName;
                }

                // Kiem tra toan bo thu muc con truoc khi ket noi neu KHONG bat --auto-shorten
                if (!autoShorten)
                {
                    for (int i = 0; i < localFiles.Length; i++)
                    {
                        string relPathChk = localFiles[i].Substring(localFolderPath.Length).TrimStart('\\', '/');
                        string relDirChk = (Path.GetDirectoryName(relPathChk) ?? "").Replace('\\', '/');
                        if (string.IsNullOrEmpty(relDirChk)) continue;
                        string mappedSubChk;
                        string effRelDirChk = nameMap.TryGetValue("DIR:" + relDirChk, out mappedSubChk) ? mappedSubChk : relDirChk;
                        string fullSubChk = remoteFolder + "/" + effRelDirChk;
                        if (!IsPrintableAscii(effRelDirChk) || Encoding.UTF8.GetByteCount(fullSubChk) > LNC_MAX_PATH_BYTES)
                        {
                            Console.WriteLine("{{\"success\":false,\"code\":\"PATH_TOO_LONG\",\"error\":\"Thu muc con '{0}' vuot gioi han 31 byte ASCII cua scif_dll.dll (khong tu dong rut gon).\"}}",
                                EscapeJson(fullSubChk));
                            return;
                        }
                    }
                }

                if (!InitAndConnect(ip, 3500))
                {
                    Cleanup();
                    Console.WriteLine("{{\"success\":false,\"error\":\"Khong the ket noi may CNC ({0})\"}}", ip);
                    return;
                }

                // Kiem tra thu muc da ton tai chua; neu co thi xoa sach tep cu ben trong trong cung phien ket noi
                bool existsOnCnc;
                List<LncFileRecord> existingRecs = ListRemoteRecords(remoteFolder, out existsOnCnc);
                if (existsOnCnc)
                {
                    if (existingRecs.Count > 0)
                    {
                        ClearDirectoryContents(remoteFolder);
                    }
                }
                else
                {
                    byte mkS1, mkS2;
                    if (!EnsureRemoteDir(remoteFolder, out mkS1, out mkS2))
                    {
                        Cleanup();
                        Console.WriteLine("{{\"success\":false,\"code\":\"PATH_TOO_LONG\",\"uploaded\":0,\"total\":{0},\"failed\":{0},\"error\":\"Khong the tao thu muc '{1}' tren may CNC (s1={2}, s2={3}).\"}}",
                            localFiles.Length, EscapeJson(remoteFolder), mkS1, mkS2);
                        return;
                    }
                }

                int successCount = 0;
                int failCount = 0;
                int renamedCount = 0;
                long totalBytes = 0;
                string firstError = "";

                // Map tung thu muc con -> (remoteDir, flattenedPrefix)
                var subDirMap = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                var subPrefixMap = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                var usedSubDirsByParent = new Dictionary<string, HashSet<string>>(StringComparer.OrdinalIgnoreCase);
                var usedFilesByDir = new Dictionary<string, HashSet<string>>(StringComparer.OrdinalIgnoreCase);
                var existingFilesCache = new Dictionary<string, HashSet<string>>(StringComparer.OrdinalIgnoreCase);
                existingFilesCache[remoteFolder] = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

                string origRootName = Path.GetFileName(localFolderPath.TrimEnd('\\', '/'));
                if (!rawDestName.Equals(origRootName, StringComparison.Ordinal)) renamedCount++;

                for (int i = 0; i < localFiles.Length; i++)
                {
                    string fPath = localFiles[i];
                    string relPath = fPath.Substring(localFolderPath.Length).TrimStart('\\', '/');
                    string relPathNorm = relPath.Replace('\\', '/');
                    string relDir = (Path.GetDirectoryName(relPath) ?? "").Replace('\\', '/');
                    string origFileName = Path.GetFileName(fPath);

                    string targetFolder = remoteFolder;
                    string flatPrefix = "";

                    if (!string.IsNullOrEmpty(relDir))
                    {
                        if (!subDirMap.ContainsKey(relDir))
                        {
                            string mappedRelDir;
                            string accPrefix = "";
                            string curRemote = remoteFolder;

                            if (nameMap.TryGetValue("DIR:" + relDir, out mappedRelDir)
                                && IsPrintableAscii(mappedRelDir)
                                && Encoding.UTF8.GetByteCount(remoteFolder + "/" + mappedRelDir) <= LNC_MAX_PATH_BYTES)
                            {
                                string nextRemote = remoteFolder + "/" + mappedRelDir;
                                byte subS1, subS2;
                                if (EnsureRemoteDir(nextRemote, out subS1, out subS2))
                                {
                                    curRemote = nextRemote;
                                    if (!existingFilesCache.ContainsKey(curRemote))
                                        existingFilesCache[curRemote] = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                                }
                                else if (!autoShorten)
                                {
                                    failCount++;
                                    if (string.IsNullOrEmpty(firstError))
                                        firstError = string.Format("Khong tao duoc thu muc con '{0}' (s1={1}, s2={2})", nextRemote, subS1, subS2);
                                    Console.WriteLine("{{\"progress\":true,\"index\":{0},\"total\":{1},\"file\":\"{2}\",\"remote_file\":\"{3}\",\"success\":false,\"error\":\"s1={4}, s2={5}\"}}",
                                        i + 1, localFiles.Length, EscapeJson(origFileName), EscapeJson(origFileName), subS1, subS2);
                                    continue;
                                }
                                else
                                {
                                    accPrefix = ShortenSegment(relDir, 5) + "~";
                                }
                            }
                            else if (autoShorten)
                            {
                                string[] segs = relDir.Split(new char[] { '/' }, StringSplitOptions.RemoveEmptyEntries);
                                for (int si = 0; si < segs.Length; si++)
                                {
                                    int availSub = LNC_MAX_PATH_BYTES - curRemote.Length - 1;
                                    if (availSub >= 5)
                                    {
                                        if (!usedSubDirsByParent.ContainsKey(curRemote))
                                            usedSubDirsByParent[curRemote] = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                                        string shortSeg = ShortenSegment(segs[si], availSub, usedSubDirsByParent[curRemote]);
                                        string nextRemote = curRemote + "/" + shortSeg;
                                        byte subS1, subS2;
                                        if (EnsureRemoteDir(nextRemote, out subS1, out subS2))
                                        {
                                            curRemote = nextRemote;
                                            if (!existingFilesCache.ContainsKey(curRemote))
                                                existingFilesCache[curRemote] = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                                        }
                                        else
                                        {
                                            accPrefix += ShortenSegment(segs[si], 5) + "~";
                                        }
                                    }
                                    else
                                    {
                                        accPrefix += ShortenSegment(segs[si], 5) + "~";
                                    }
                                }
                            }
                            else
                            {
                                string nextRemote = remoteFolder + "/" + relDir;
                                byte subS1, subS2;
                                if (!EnsureRemoteDir(nextRemote, out subS1, out subS2))
                                {
                                    failCount++;
                                    if (string.IsNullOrEmpty(firstError))
                                        firstError = string.Format("Khong tao duoc thu muc con '{0}' (s1={1}, s2={2})", nextRemote, subS1, subS2);
                                    Console.WriteLine("{{\"progress\":true,\"index\":{0},\"total\":{1},\"file\":\"{2}\",\"remote_file\":\"{3}\",\"success\":false,\"error\":\"s1={4}, s2={5}\"}}",
                                        i + 1, localFiles.Length, EscapeJson(origFileName), EscapeJson(origFileName), subS1, subS2);
                                    continue;
                                }
                                curRemote = nextRemote;
                                if (!existingFilesCache.ContainsKey(curRemote))
                                    existingFilesCache[curRemote] = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                            }

                            subDirMap[relDir] = curRemote;
                            subPrefixMap[relDir] = accPrefix;
                        }
                        targetFolder = subDirMap[relDir];
                        flatPrefix = subPrefixMap[relDir];
                    }

                    if (!usedFilesByDir.ContainsKey(targetFolder))
                        usedFilesByDir[targetFolder] = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

                    string mappedFileName;
                    string remoteFileName;
                    if (nameMap.TryGetValue("FILE:" + relPathNorm, out mappedFileName)
                        && IsPrintableAscii(mappedFileName)
                        && Encoding.UTF8.GetByteCount(mappedFileName) <= LNC_MAX_NAME_BYTES)
                    {
                        remoteFileName = NormalizeLncFileName(mappedFileName, LNC_MAX_NAME_BYTES, usedFilesByDir[targetFolder]);
                    }
                    else
                    {
                        string candidateRaw = string.IsNullOrEmpty(flatPrefix) ? origFileName : (flatPrefix + origFileName);
                        remoteFileName = NormalizeLncFileName(candidateRaw, LNC_MAX_NAME_BYTES, usedFilesByDir[targetFolder]);
                    }
                    if (remoteFileName != origFileName) renamedCount++;

                    HashSet<string> existingInDir = existingFilesCache.ContainsKey(targetFolder)
                        ? existingFilesCache[targetFolder]
                        : new HashSet<string>(StringComparer.OrdinalIgnoreCase);

                    byte s1, s2;
                    bool ok = UploadSingleFile(targetFolder, fPath, remoteFileName, existingInDir, out s1, out s2);
                    if (ok)
                    {
                        successCount++;
                        totalBytes += new FileInfo(fPath).Length;
                        Console.WriteLine("{{\"progress\":true,\"index\":{0},\"total\":{1},\"file\":\"{2}\",\"remote_file\":\"{3}\",\"success\":true}}",
                            i + 1, localFiles.Length, EscapeJson(origFileName), EscapeJson(remoteFileName));
                    }
                    else
                    {
                        failCount++;
                        if (string.IsNullOrEmpty(firstError))
                            firstError = string.Format("{0} (s1={1}, s2={2})", origFileName, s1, s2);
                        Console.WriteLine("{{\"progress\":true,\"index\":{0},\"total\":{1},\"file\":\"{2}\",\"remote_file\":\"{3}\",\"success\":false,\"error\":\"s1={4}, s2={5}\"}}",
                            i + 1, localFiles.Length, EscapeJson(origFileName), EscapeJson(remoteFileName), s1, s2);
                    }
                    Thread.Sleep(20);
                }

                Cleanup();
                bool overallSuccess = (failCount == 0 && successCount == localFiles.Length);
                if (overallSuccess)
                {
                    Console.WriteLine("{{\"success\":true,\"uploaded\":{0},\"total\":{1},\"failed\":0,\"bytes\":{2},\"remote_folder\":\"{3}\",\"renamed_count\":{4},\"message\":\"Nap thanh cong {0}/{1} tep sang may CNC!\"}}",
                        successCount, localFiles.Length, totalBytes, EscapeJson(remoteFolder), renamedCount);
                }
                else
                {
                    Console.WriteLine("{{\"success\":false,\"uploaded\":{0},\"total\":{1},\"failed\":{2},\"bytes\":{3},\"remote_folder\":\"{4}\",\"renamed_count\":{5},\"error\":\"Chi nap duoc {0}/{1} tep ({2} tep loi, vi du: {6})\"}}",
                        successCount, localFiles.Length, failCount, totalBytes, EscapeJson(remoteFolder), renamedCount, EscapeJson(firstError));
                }
            }
            else if (cmd == "upload_batch")
            {
                if (args.Length < 4)
                {
                    Console.WriteLine("{\"success\":false,\"error\":\"Usage: upload_batch <ip> <remoteFolder> <listFilePath>\"}");
                    return;
                }
                string ip = args[1];
                string remoteFolder = NormalizeRemoteFolder(args[2]);
                string listFilePath = args[3];

                if (!File.Exists(listFilePath))
                {
                    Console.WriteLine("{{\"success\":false,\"error\":\"Danh sach file khong ton tai: {0}\"}}", EscapeJson(listFilePath));
                    return;
                }

                string[] lines = File.ReadAllLines(listFilePath, Encoding.UTF8);
                List<string> validFiles = new List<string>();
                foreach (string line in lines)
                {
                    string trimmed = line.Trim();
                    if (!string.IsNullOrEmpty(trimmed) && File.Exists(trimmed))
                    {
                        validFiles.Add(trimmed);
                    }
                }

                if (validFiles.Count == 0)
                {
                    Console.WriteLine("{\"success\":false,\"uploaded\":0,\"total\":0,\"failed\":0,\"error\":\"Khong co file hop le.\"}");
                    return;
                }

                if (!InitAndConnect(ip, 3500))
                {
                    Cleanup();
                    Console.WriteLine("{{\"success\":false,\"error\":\"Khong the ket noi may CNC ({0})\"}}", ip);
                    return;
                }

                bool dirReady = true;
                byte mkS1 = 0, mkS2 = 2;
                if (remoteFolder != DEFAULT_FOLDER)
                {
                    bool alreadyExists;
                    ListRemoteRecords(remoteFolder, out alreadyExists);
                    if (!alreadyExists)
                    {
                        dirReady = EnsureRemoteDir(remoteFolder, out mkS1, out mkS2);
                    }
                }
                if (!dirReady)
                {
                    Cleanup();
                    Console.WriteLine("{{\"success\":false,\"uploaded\":0,\"total\":{0},\"failed\":{0},\"error\":\"Khong the tao thu muc '{1}' tren CNC (s1={2}, s2={3})\"}}",
                        validFiles.Count, EscapeJson(remoteFolder), mkS1, mkS2);
                    return;
                }

                // Lay danh sach tep hien co tren thu muc dich 1 lan duy nhat de tranh goi delete thua
                bool listOk;
                List<LncFileRecord> existingRecs = ListRemoteRecords(remoteFolder, out listOk);
                HashSet<string> existingFiles = null;
                if (listOk)
                {
                    existingFiles = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    foreach (var r in existingRecs)
                    {
                        if (!IsRecordFolder(r.GetName().Trim()))
                            existingFiles.Add(r.GetName().Trim());
                    }
                }

                bool batchAutoShorten;
                Dictionary<string, string> batchNameMap;
                ParseUploadFlags(args, 4, out batchAutoShorten, out batchNameMap);

                var usedNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                int successCount = 0;
                int failCount = 0;
                int renamedCount = 0;
                long totalBytes = 0;
                string firstError = "";

                for (int i = 0; i < validFiles.Count; i++)
                {
                    string fPath = validFiles[i];
                    string origName = Path.GetFileName(fPath);
                    string mappedBatchName;
                    string targetName;
                    if ((batchNameMap.TryGetValue("FILE:" + fPath, out mappedBatchName) || batchNameMap.TryGetValue("FILE:" + origName, out mappedBatchName))
                        && IsPrintableAscii(mappedBatchName)
                        && Encoding.UTF8.GetByteCount(mappedBatchName) <= LNC_MAX_NAME_BYTES)
                    {
                        targetName = NormalizeLncFileName(mappedBatchName, LNC_MAX_NAME_BYTES, usedNames);
                    }
                    else
                    {
                        targetName = NormalizeLncFileName(origName, LNC_MAX_NAME_BYTES, usedNames);
                    }
                    if (targetName != origName) renamedCount++;

                    byte s1, s2;
                    bool ok = UploadSingleFile(remoteFolder, fPath, targetName, existingFiles, out s1, out s2);
                    if (ok)
                    {
                        successCount++;
                        totalBytes += new FileInfo(fPath).Length;
                        Console.WriteLine("{{\"progress\":true,\"index\":{0},\"total\":{1},\"file\":\"{2}\",\"remote_file\":\"{3}\",\"success\":true}}",
                            i + 1, validFiles.Count, EscapeJson(origName), EscapeJson(targetName));
                    }
                    else
                    {
                        failCount++;
                        if (string.IsNullOrEmpty(firstError))
                            firstError = string.Format("{0} (s1={1}, s2={2})", origName, s1, s2);
                        Console.WriteLine("{{\"progress\":true,\"index\":{0},\"total\":{1},\"file\":\"{2}\",\"remote_file\":\"{3}\",\"success\":false,\"error\":\"s1={4}, s2={5}\"}}",
                            i + 1, validFiles.Count, EscapeJson(origName), EscapeJson(targetName), s1, s2);
                    }
                    Thread.Sleep(20);
                }

                Cleanup();
                bool overallSuccess = (failCount == 0 && successCount == validFiles.Count);
                if (overallSuccess)
                {
                    Console.WriteLine("{{\"success\":true,\"uploaded\":{0},\"total\":{1},\"failed\":0,\"bytes\":{2},\"renamed_count\":{3},\"message\":\"Nap thanh cong {0}/{1} tep sang may CNC!\"}}",
                        successCount, validFiles.Count, totalBytes, renamedCount);
                }
                else
                {
                    Console.WriteLine("{{\"success\":false,\"uploaded\":{0},\"total\":{1},\"failed\":{2},\"bytes\":{3},\"renamed_count\":{4},\"error\":\"Chi nap duoc {0}/{1} tep ({2} tep loi, vi du: {5})\"}}",
                        successCount, validFiles.Count, failCount, totalBytes, renamedCount, EscapeJson(firstError));
                }
            }
            else if (cmd == "download")
            {
                if (args.Length < 4)
                {
                    Console.WriteLine("{\"success\":false,\"error\":\"Usage: download <ip> [remoteFolder] <fileName> <localSavePath>\"}");
                    return;
                }
                string ip = args[1];
                string remoteFolder = args.Length >= 5 ? NormalizeRemoteFolder(args[2]) : DEFAULT_FOLDER;
                string fileName = (args.Length >= 5 ? args[3] : args[2]).TrimStart('/', '\\');
                string localSavePath = args.Length >= 5 ? args[4] : args[3];

                string dir = Path.GetDirectoryName(localSavePath);
                if (!string.IsNullOrEmpty(dir) && !Directory.Exists(dir))
                {
                    Directory.CreateDirectory(dir);
                }
                string fullSavePath = Path.GetFullPath(localSavePath);
                bool useTempDl = NeedsTempAsciiCopy(fullSavePath);
                string dlTargetPath = useTempDl
                    ? Path.Combine(Path.GetTempPath(), "lnc_dl_" + Guid.NewGuid().ToString("N").Substring(0, 10) + ".tmp")
                    : fullSavePath;

                if (!InitAndConnect(ip, 3500))
                {
                    Cleanup();
                    Console.WriteLine("{{\"success\":false,\"error\":\"Khong the ket noi may CNC ({0})\"}}", ip);
                    return;
                }

                byte d1, d2;
                int waitDone = 0;
                while (scif_FtpCheckDone(out d1, out d2) == 1 && waitDone < 2000)
                {
                    Application.DoEvents();
                    Thread.Sleep(20);
                    waitDone += 20;
                }

                int dlRes = scif_FtpDownloadFile2(LNC_MODE, remoteFolder, fileName, dlTargetPath);
                if (dlRes == 0)
                {
                    Cleanup();
                    Console.WriteLine("{{\"success\":false,\"error\":\"LNC Driver tu choi lenh tai file ({0})\"}}", EscapeJson(fileName));
                    return;
                }

                byte s1 = 0, s2 = 0;
                int waited = 0;
                while (waited < 60000)
                {
                    Application.DoEvents();
                    Thread.Sleep(30);
                    waited += 30;
                    int done = scif_FtpCheckDone(out s1, out s2);
                    if (done != 0) break;
                }

                Cleanup();
                if (s2 == 2 && File.Exists(dlTargetPath))
                {
                    if (useTempDl)
                    {
                        try
                        {
                            File.Copy(dlTargetPath, fullSavePath, true);
                            File.Delete(dlTargetPath);
                        }
                        catch (Exception ex)
                        {
                            Console.WriteLine("{{\"success\":false,\"error\":\"Loi luu tep ve PC: {0}\"}}", EscapeJson(ex.Message));
                            return;
                        }
                    }
                    long sz = new FileInfo(fullSavePath).Length;
                    Console.WriteLine("{{\"success\":true,\"size\":{0},\"message\":\"Tai file tu CNC ve may tinh thanh cong ({0} bytes)!\"}}", sz);
                }
                else
                {
                    if (useTempDl && File.Exists(dlTargetPath)) { try { File.Delete(dlTargetPath); } catch { } }
                    Console.WriteLine("{{\"success\":false,\"error\":\"Loi khi tai file tu CNC (status={0}, s2={1})\"}}", s1, s2);
                }
            }
            else if (cmd == "delete")
            {
                if (args.Length < 3)
                {
                    Console.WriteLine("{\"success\":false,\"error\":\"Usage: delete <ip> [remoteFolder] <fileName>\"}");
                    return;
                }
                string ip = args[1];
                string remoteFolder = args.Length >= 4 ? NormalizeRemoteFolder(args[2]) : DEFAULT_FOLDER;
                string fileName = (args.Length >= 4 ? args[3] : args[2]).TrimStart('/', '\\');

                if (!InitAndConnect(ip, 3500))
                {
                    Cleanup();
                    Console.WriteLine("{{\"success\":false,\"error\":\"Khong the ket noi may CNC ({0})\"}}", ip);
                    return;
                }

                byte s1, s2;
                bool ok = DeleteSingleFile(remoteFolder, fileName, out s1, out s2);
                Cleanup();

                if (ok)
                {
                    Console.WriteLine("{{\"success\":true,\"message\":\"Da xoa '{0}' tren may CNC thanh cong!\"}}", EscapeJson(fileName));
                }
                else
                {
                    Console.WriteLine("{{\"success\":false,\"error\":\"Loi khi xoa file tren CNC (status={0}, s2={1})\"}}", s1, s2);
                }
            }
            else if (cmd == "delete_folder" || cmd == "delete_dir")
            {
                if (args.Length < 3)
                {
                    Console.WriteLine("{\"success\":false,\"error\":\"Usage: delete_folder <ip> <remoteFolder> [folderName]\"}");
                    return;
                }
                string ip = args[1];
                string rawFolder = args.Length >= 4 ? (args[2].TrimEnd('/', '\\') + "/" + args[3].TrimStart('/', '\\')) : args[2];
                string targetFolder = NormalizeRemoteFolder(rawFolder);

                if (targetFolder == DEFAULT_FOLDER || targetFolder == "ncfiles_0")
                {
                    Console.WriteLine("{\"success\":false,\"error\":\"Khong duoc phep xoa thu muc goc tren may CNC!\"}");
                    return;
                }

                if (!InitAndConnect(ip, 3500))
                {
                    Cleanup();
                    Console.WriteLine("{{\"success\":false,\"error\":\"Khong the ket noi may CNC ({0})\"}}", ip);
                    return;
                }

                int deletedFiles = 0;
                int deletedFolders = 0;
                bool ok = DeleteDirectoryRecursive(targetFolder, ref deletedFiles, ref deletedFolders);
                Cleanup();

                if (ok)
                {
                    Console.WriteLine("{{\"success\":true,\"deleted_files\":{0},\"deleted_folders\":{1},\"message\":\"Da xoa sach thu muc va toan bo {0} tep ben trong tren CNC!\"}}",
                        deletedFiles, deletedFolders);
                }
                else
                {
                    Console.WriteLine("{{\"success\":false,\"deleted_files\":{0},\"deleted_folders\":{1},\"error\":\"Khong the xoa hoan toan thu muc tren CNC.\"}}",
                        deletedFiles, deletedFolders);
                }
            }
            else if (cmd == "delete_batch")
            {
                if (args.Length < 4)
                {
                    Console.WriteLine("{\"success\":false,\"error\":\"Usage: delete_batch <ip> <remoteFolder> <files_separated_by_semicolon>\"}");
                    return;
                }
                string ip = args[1];
                string remoteFolder = NormalizeRemoteFolder(args[2]);
                string[] files = args[3].Split(new char[] { ';', '|' }, StringSplitOptions.RemoveEmptyEntries);

                if (!InitAndConnect(ip, 3500))
                {
                    Cleanup();
                    Console.WriteLine("{{\"success\":false,\"error\":\"Khong the ket noi may CNC ({0})\"}}", ip);
                    return;
                }

                int successCount = 0;
                int failCount = 0;

                foreach (string rawFile in files)
                {
                    string fName = rawFile.Trim().TrimStart('/', '\\');
                    if (string.IsNullOrEmpty(fName)) continue;

                    byte s1, s2;
                    bool ok = DeleteSingleFile(remoteFolder, fName, out s1, out s2);
                    if (ok)
                    {
                        successCount++;
                        Console.WriteLine("{{\"progress\":true,\"file\":\"{0}\",\"success\":true}}", EscapeJson(fName));
                    }
                    else
                    {
                        failCount++;
                        Console.WriteLine("{{\"progress\":true,\"file\":\"{0}\",\"success\":false}}", EscapeJson(fName));
                    }
                }

                Cleanup();
                bool overallSuccess = successCount > 0 || files.Length == 0;
                Console.WriteLine("{{\"success\":{0},\"deleted\":{1},\"failed\":{2},\"total\":{3},\"message\":\"Da xoa {1}/{3} tep tren may CNC!\"}}",
                    overallSuccess ? "true" : "false", successCount, failCount, files.Length);
            }
            else if (cmd == "mkdir")
            {
                if (args.Length < 3)
                {
                    Console.WriteLine("{\"success\":false,\"error\":\"Usage: mkdir <ip> <remoteFolder>\"}");
                    return;
                }
                string ip = args[1];
                string remoteFolder = NormalizeRemoteFolder(args[2]);

                if (!InitAndConnect(ip, 3500))
                {
                    Cleanup();
                    Console.WriteLine("{{\"success\":false,\"error\":\"Khong the ket noi may CNC ({0})\"}}", ip);
                    return;
                }

                bool ok = EnsureRemoteDir(remoteFolder);
                Cleanup();
                if (ok)
                {
                    Console.WriteLine("{{\"success\":true,\"message\":\"Tao thu muc '{0}' tren CNC thanh cong!\"}}", EscapeJson(remoteFolder));
                }
                else
                {
                    Console.WriteLine("{{\"success\":false,\"error\":\"Khong the tao thu muc '{0}' tren CNC\"}}", EscapeJson(remoteFolder));
                }
            }
            else
            {
                Console.WriteLine("{{\"success\":false,\"error\":\"Unknown command: {0}\"}}", EscapeJson(cmd));
            }
        }
        catch (Exception ex)
        {
            Cleanup();
            Console.WriteLine("{{\"success\":false,\"error\":\"{0}\"}}", EscapeJson(ex.Message));
        }
    }
}
