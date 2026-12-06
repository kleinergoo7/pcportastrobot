// zar-tool: startup-only ZArchive access for Linux setup.
// Mirrors AstroHybrid.App GameSource/GameValidator behavior:
//   validate   - index check + decompress required startup entries only (never data/)
//   materialize - extract only startup entries for the relinker
//   create     - pack a directory (tests)
// The game archive itself is only ever opened read-only.
#include <algorithm>
#include <cctype>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <string_view>
#include <vector>

#include "zarchive/zarchivereader.h"
#include "zarchive/zarchivewriter.h"

namespace fs = std::filesystem;

static bool iequals(std::string_view a, std::string_view b) {
    if (a.size() != b.size()) return false;
    for (size_t i = 0; i < a.size(); i++)
        if (std::tolower((unsigned char)a[i]) != std::tolower((unsigned char)b[i])) return false;
    return true;
}
static bool istarts(std::string_view s, std::string_view prefix) {
    if (s.size() < prefix.size()) return false;
    return iequals(s.substr(0, prefix.size()), prefix);
}
static bool iends(std::string_view s, std::string_view suffix) {
    if (s.size() < suffix.size()) return false;
    return iequals(s.substr(s.size() - suffix.size()), suffix);
}

static void progress(int pct, const std::string& msg) {
    std::fprintf(stderr, "PROGRESS %d %s\n", pct, msg.c_str());
}

// Streaming read with rolling checksum; returns false on short read.
static uint64_t g_totalRead = 0;
static uint64_t g_checksum = 1469598103934665603ull;
static bool readFully(ZArchiveReader* ar, uint32_t h, const std::string& label, uint64_t size) {
    std::vector<char> buf(1 << 20);
    uint64_t off = 0;
    while (off < size) {
        uint64_t want = std::min<uint64_t>(buf.size(), size - off);
        uint64_t got = ar->ReadFromFile(h, off, want, buf.data());
        if (got == 0) {
            std::fprintf(stderr, "ERROR read failed at %llu/%llu: %s\n",
                         (unsigned long long)off, (unsigned long long)size, label.c_str());
            return false;
        }
        for (uint64_t i = 0; i < got; i++) {
            g_checksum ^= (uint8_t)buf[i];
            g_checksum *= 1099511628211ull;
        }
        off += got;
        g_totalRead += got;
    }
    return true;
}

// Minimal JSON string-field scan: "name" : "value" (no escapes needed for ids/versions).
static std::string jsonField(const std::string& json, const char* name) {
    std::string key = std::string("\"") + name + "\"";
    size_t pos = json.find(key);
    if (pos == std::string::npos) return "";
    pos = json.find(':', pos + key.size());
    if (pos == std::string::npos) return "";
    pos = json.find('"', pos);
    if (pos == std::string::npos) return "";
    size_t end = json.find('"', pos + 1);
    if (end == std::string::npos) return "";
    return json.substr(pos + 1, end - pos - 1);
}
static bool isAstroBotMetadata(const std::string& json) {
    if (json.find("10002684") != std::string::npos) return true;
    std::string upper;
    upper.reserve(json.size());
    for (char c : json) {
        if (c != ' ' && c != '\t' && c != '\r' && c != '\n') upper.push_back(std::toupper((unsigned char)c));
    }
    return upper.find("ASTROBOT") != std::string::npos;
}

struct Required {
    std::string arcPath;
    uint32_t handle;
    uint64_t size;
};

static int collectRequired(ZArchiveReader* ar, std::vector<Required>& out, std::string& error,
                           bool& hasDataDir) {
    out.clear();
    hasDataDir = false;
    auto rootEboot = ar->LookUp("eboot.bin", true, false);
    auto app0dir = ar->LookUp("app0", false, true);
    if (rootEboot == ZARCHIVE_INVALID_NODE) {
        if (app0dir != ZARCHIVE_INVALID_NODE) {
            error = "The ZArchive has a wrapped app0/ root. Store app0's contents at the archive root, without an app0/ prefix.";
        } else {
            error = "eboot.bin not found in the selected ZArchive.";
        }
        return 1;
    }
    auto sceMod = ar->LookUp("sce_module", false, true);
    auto sceSys = ar->LookUp("sce_sys", false, true);
    auto data = ar->LookUp("data", false, true);
    if (sceMod == ZARCHIVE_INVALID_NODE) { error = "Required directory 'sce_module' not found in the ZArchive."; return 1; }
    if (sceSys == ZARCHIVE_INVALID_NODE) { error = "Required directory 'sce_sys' not found in the ZArchive."; return 1; }
    if (data == ZARCHIVE_INVALID_NODE) { error = "Required directory 'data' not found in the ZArchive."; return 1; }
    hasDataDir = true;

    out.push_back({"eboot.bin", rootEboot, ar->GetFileSize(rootEboot)});

    uint32_t n = ar->GetDirEntryCount(sceMod);
    int prxCount = 0;
    for (uint32_t i = 0; i < n; i++) {
        ZArchiveReader::DirEntry e;
        if (!ar->GetDirEntry(sceMod, i, e) || !e.isFile) continue;
        std::string name(e.name);
        if (!iends(name, ".prx")) continue;
        if (iends(name, ".guest.prx")) continue;
        std::string full = std::string("sce_module/") + name;
        auto h = ar->LookUp(full, true, false);
        if (h == ZARCHIVE_INVALID_NODE) continue;
        out.push_back({full, h, ar->GetFileSize(h)});
        prxCount++;
    }
    if (prxCount == 0) { error = "No original .prx modules were found in 'sce_module'."; return 1; }

    uint32_t ns = ar->GetDirEntryCount(sceSys);
    for (uint32_t i = 0; i < ns; i++) {
        ZArchiveReader::DirEntry e;
        if (!ar->GetDirEntry(sceSys, i, e) || !e.isFile) continue;
        std::string full = std::string("sce_sys/") + std::string(e.name);
        auto h = ar->LookUp(full, true, false);
        if (h == ZARCHIVE_INVALID_NODE) continue;
        out.push_back({full, h, ar->GetFileSize(h)});
    }
    for (auto name : {"args.txt", "param.sfx"}) {
        auto h = ar->LookUp(name, true, false);
        if (h != ZARCHIVE_INVALID_NODE) out.push_back({name, h, ar->GetFileSize(h)});
    }
    return 0;
}

static std::string readSmall(ZArchiveReader* ar, uint32_t h, uint64_t size, uint64_t cap, bool& ok) {
    ok = false;
    if (size > cap) return "";
    std::string data;
    data.resize((size_t)size);
    uint64_t off = 0;
    while (off < size) {
        uint64_t want = std::min<uint64_t>(1 << 20, size - off);
        uint64_t got = ar->ReadFromFile(h, off, want, data.data() + off);
        if (got == 0) return "";
        off += got;
    }
    ok = true;
    return data;
}

static int cmdValidate(const char* zarPath, uint64_t minEboot) {
    g_totalRead = 0;
    g_checksum = 1469598103934665603ull;
    ZArchiveReader* ar = ZArchiveReader::OpenFromFile(zarPath);
    if (!ar) { std::fprintf(stderr, "ERROR not a readable ZArchive: %s\n", zarPath); return 1; }
    std::vector<Required> req;
    std::string error;
    bool hasData = false;
    if (collectRequired(ar, req, error, hasData)) { std::fprintf(stderr, "ERROR %s\n", error.c_str()); return 1; }

    uint64_t requiredBytes = 0;
    for (auto& r : req) requiredBytes += r.size;
    uint64_t done = 0;
    int idx = 0;
    for (auto& r : req) {
        if (!readFully(ar, r.handle, r.arcPath, r.size)) {
            std::fprintf(stderr, "ERROR entry failed validation: %s\n", r.arcPath.c_str());
            return 1;
        }
        done += r.size;
        int pct = requiredBytes ? (int)(done * 99 / requiredBytes) : 99;
        if ((idx++ & 3) == 0 || done == requiredBytes) progress(pct, std::string("Checking ") + r.arcPath);
    }

    std::string titleId, version, paramJson;
    auto pj = ar->LookUp("sce_sys/param.json", true, false);
    if (pj != ZARCHIVE_INVALID_NODE) {
        bool ok = false;
        std::string data = readSmall(ar, pj, ar->GetFileSize(pj), 16 << 20, ok);
        if (!ok) { std::fprintf(stderr, "ERROR sce_sys/param.json is unreadable.\n"); return 1; }
        paramJson = data;
        titleId = jsonField(data, "titleId");
        version = jsonField(data, "contentVersion");
    }
    auto sfx = ar->LookUp("param.sfx", true, false);
    if (sfx != ZARCHIVE_INVALID_NODE) {
        bool ok = false;
        std::string data = readSmall(ar, sfx, ar->GetFileSize(sfx), 16 << 20, ok);
        if (ok) {
            size_t pos = 0;
            while (pos < data.size()) {
                size_t eol = data.find('\n', pos);
                std::string line = data.substr(pos, eol == std::string::npos ? std::string::npos : eol - pos);
                if (!line.empty() && line.back() == '\r') line.pop_back();
                size_t eq = line.find('=');
                if (eq != std::string::npos) {
                    std::string k = line.substr(0, eq), v = line.substr(eq + 1);
                    auto trim = [](std::string s) {
                        while (!s.empty() && std::isspace((unsigned char)s.front())) s.erase(s.begin());
                        while (!s.empty() && std::isspace((unsigned char)s.back())) s.pop_back();
                        return s;
                    };
                    k = trim(k);
                    v = trim(v);
                    if (iequals(k, "TITLE_ID") && titleId.empty()) titleId = v;
                    if (iequals(k, "VERSION") && version.empty()) version = v;
                }
                if (eol == std::string::npos) break;
                pos = eol + 1;
            }
        }
    }
    if (titleId.empty()) {
        std::string base = fs::path(zarPath).filename().string();
        if (base.size() >= 9 && istarts(base, "PPSA")) titleId = base.substr(0, 9);
        for (auto& c : titleId) c = std::toupper((unsigned char)c);
    }
    if (!titleId.empty() && titleId != "PPSA21567" && (paramJson.empty() || !isAstroBotMetadata(paramJson))) {
        std::fprintf(stderr, "ERROR this dump (%s) does not appear to be Astro Bot.\n", titleId.c_str());
        return 1;
    }
    uint64_t ebootSize = req.empty() ? 0 : req[0].size;
    if (ebootSize < minEboot) {
        std::fprintf(stderr, "ERROR eboot.bin is too small (%llu bytes).\n", (unsigned long long)ebootSize);
        return 1;
    }
    progress(100, "ZArchive validated successfully.");
    std::printf("RESULT=VALID\nTITLE_ID=%s\nVERSION=%s\nEBOOT_SIZE=%llu\nREQUIRED_BYTES=%llu\n",
                titleId.c_str(), version.c_str(),
                (unsigned long long)ebootSize, (unsigned long long)requiredBytes);
    return 0;
}

static int cmdMaterialize(const char* zarPath, const char* outDir) {
    fs::path src = fs::absolute(zarPath);
    fs::path out = fs::absolute(outDir);
    std::string outS = out.string() + "/";
    std::string srcS = src.string();
    if (srcS.size() >= outS.size() && iequals(srcS.substr(0, outS.size()), outS)) {
        std::fprintf(stderr, "ERROR the source archive cannot be inside the generated setup directory.\n");
        return 1;
    }
    ZArchiveReader* ar = ZArchiveReader::OpenFromFile(src);
    if (!ar) { std::fprintf(stderr, "ERROR not a readable ZArchive: %s\n", zarPath); return 1; }
    std::vector<Required> req;
    std::string error;
    bool hasData = false;
    if (collectRequired(ar, req, error, hasData)) { std::fprintf(stderr, "ERROR %s\n", error.c_str()); return 1; }

    uint64_t total = 0;
    for (auto& r : req) total += r.size;
    std::error_code ec;
    fs::remove_all(out, ec);
    fs::create_directories(out, ec);
    if (ec) { std::fprintf(stderr, "ERROR cannot create %s: %s\n", out.c_str(), ec.message().c_str()); return 1; }

    uint64_t done = 0;
    std::vector<char> buf(1 << 20);
    for (auto& r : req) {
        fs::path target = out / r.arcPath;
        fs::create_directories(target.parent_path(), ec);
        std::ofstream f(target, std::ios::binary | std::ios::trunc);
        if (!f) { std::fprintf(stderr, "ERROR cannot write %s\n", target.c_str()); return 1; }
        uint64_t off = 0;
        while (off < r.size) {
            uint64_t want = std::min<uint64_t>(buf.size(), r.size - off);
            uint64_t got = ar->ReadFromFile(r.handle, off, want, buf.data());
            if (got == 0) { std::fprintf(stderr, "ERROR entry read failed: %s\n", r.arcPath.c_str()); return 1; }
            f.write(buf.data(), (std::streamsize)got);
            if (!f) { std::fprintf(stderr, "ERROR entry write failed: %s\n", target.c_str()); return 1; }
            off += got;
            done += got;
        }
        int pct = total ? (int)(done * 99 / total) : 99;
        progress(pct, std::string("Extracting ") + r.arcPath);
    }
    progress(100, "Archive setup files are ready.");
    std::printf("RESULT=OK\nFILES=%zu\nBYTES=%llu\nOUT=%s\n",
                req.size(), (unsigned long long)total, out.c_str());
    return 0;
}

struct WriterCtx {
    std::ofstream* out = nullptr;
};

static void cbNewFile(int32_t, void* ctx) { (void)ctx; }
static void cbWrite(const void* data, size_t length, void* ctx) {
    auto* c = static_cast<WriterCtx*>(ctx);
    c->out->write(static_cast<const char*>(data), (std::streamsize)length);
}

static int cmdCreate(const char* srcDir, const char* outZar) {
    fs::path root = fs::absolute(srcDir);
    std::ofstream out(outZar, std::ios::binary | std::ios::trunc);
    if (!out) { std::fprintf(stderr, "ERROR cannot write %s\n", outZar); return 1; }
    WriterCtx ctx{&out};
    ZArchiveWriter writer(cbNewFile, cbWrite, &ctx);
    std::vector<fs::path> files;
    for (auto it = fs::recursive_directory_iterator(root); it != fs::recursive_directory_iterator(); ++it) {
        if (it->is_directory()) continue;
        files.push_back(it->path());
    }
    std::sort(files.begin(), files.end());
    // Directories first (explicit entries mirror dumps with sce_module/sce_sys/data markers).
    std::vector<fs::path> dirs;
    for (auto it = fs::recursive_directory_iterator(root); it != fs::recursive_directory_iterator(); ++it) {
        if (it->is_directory()) dirs.push_back(it->path());
    }
    std::sort(dirs.begin(), dirs.end());
    for (auto& d : dirs) {
        std::string rel = fs::relative(d, root).generic_string();
        if (!rel.empty()) writer.MakeDir(rel.c_str(), false);
    }
    std::vector<char> buf(1 << 20);
    for (auto& f : files) {
        std::string rel = fs::relative(f, root).generic_string();
        if (!writer.StartNewFile(rel.c_str())) { std::fprintf(stderr, "ERROR cannot add %s\n", rel.c_str()); return 1; }
        std::ifstream in(f, std::ios::binary);
        while (in) {
            in.read(buf.data(), (std::streamsize)buf.size());
            std::streamsize got = in.gcount();
            if (got > 0) writer.AppendData(buf.data(), (size_t)got);
        }
    }
    writer.Finalize();
    out.flush();
    std::printf("RESULT=OK\nOUT=%s\n", outZar);
    return 0;
}

int main(int argc, char** argv) {
    if (argc < 2) {
        std::fprintf(stderr, "usage: zar-tool <validate|materialize|create> ...\n");
        return 2;
    }
    std::string cmd = argv[1];
    if (cmd == "validate") {
        if (argc < 3) { std::fprintf(stderr, "usage: zar-tool validate <archive.zar> [--min-eboot-size N]\n"); return 2; }
        uint64_t minEboot = 100000000ull;
        for (int i = 3; i + 1 < argc; i++) {
            if (std::string(argv[i]) == "--min-eboot-size") minEboot = std::strtoull(argv[i + 1], nullptr, 10);
        }
        return cmdValidate(argv[2], minEboot);
    }
    if (cmd == "materialize") {
        if (argc < 4) { std::fprintf(stderr, "usage: zar-tool materialize <archive.zar> <outdir>\n"); return 2; }
        return cmdMaterialize(argv[2], argv[3]);
    }
    if (cmd == "create") {
        if (argc < 4) { std::fprintf(stderr, "usage: zar-tool create <srcdir> <out.zar>\n"); return 2; }
        return cmdCreate(argv[2], argv[3]);
    }
    std::fprintf(stderr, "unknown command: %s\n", cmd.c_str());
    return 2;
}
