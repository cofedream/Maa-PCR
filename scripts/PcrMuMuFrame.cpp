// Read one frame from an existing MuMu instance. No input API or resident process.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <bcrypt.h>
#include <shlobj.h>
#include <algorithm>
#include <charconv>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>
#include <cstdio>
#include <io.h>
#include <fcntl.h>

namespace {
using bytes = std::vector<unsigned char>;
constexpr int width = 1920, height = 1080, stride = width * 4, size = height * stride;

struct Handle {
    HANDLE h;
    ~Handle() { if (h && h != INVALID_HANDLE_VALUE) CloseHandle(h); }
};

template<class T> bool positive(const char* arg, T& value) {
    auto end = arg + std::strlen(arg);
    auto parsed = std::from_chars(arg, end, value);
    return *arg != '0' && parsed.ec == std::errc{} && parsed.ptr == end && value > 0;
}

bool same_process(HANDLE process, uint64_t birth) {
    FILETIME created{}, exit{}, kernel{}, user{};
    return GetProcessTimes(process, &created, &exit, &kernel, &user)
        && (uint64_t(created.dwHighDateTime) << 32 | created.dwLowDateTime) == birth
        && WaitForSingleObject(process, 0) == WAIT_TIMEOUT;
}

HMODULE renderer(const std::wstring& root) {
    const auto name = root + LR"(\nx_device\12.0\shell\sdk\external_renderer_ipc.dll)";
    Handle file{ CreateFileW(name.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr,
                             OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr) };
    if (file.h == INVALID_HANDLE_VALUE) return nullptr;
    wchar_t finalPath[1024]{};
    auto len = GetFinalPathNameByHandleW(file.h, finalPath, 1024, FILE_NAME_NORMALIZED);
    if (!len || len >= 1024 || finalPath != std::wstring(LR"(\\?\)") + name) return nullptr;
    LARGE_INTEGER length{};
    if (!GetFileSizeEx(file.h, &length) || length.QuadPart != 220152) return nullptr;
    bytes dll(220152);
    DWORD n{};
    if (!ReadFile(file.h, dll.data(), DWORD(dll.size()), &n, nullptr) || n != dll.size()) return nullptr;
    unsigned char digest[32]{};
    constexpr unsigned char expected[32] = {
        0x8d,0xed,0x2b,0x5d,0x33,0x4c,0xbe,0x87,0x5e,0x7e,0x12,0x23,0xbb,0x0b,0x5d,0x0e,
        0xaa,0x3f,0xca,0xf1,0xb1,0x55,0x8e,0x9a,0x9d,0x15,0x09,0x5e,0x41,0xe0,0x2d,0x0f };
    if (BCryptHash(BCRYPT_SHA256_ALG_HANDLE, nullptr, 0, dll.data(), n, digest, sizeof digest) != 0
        || std::memcmp(digest, expected, sizeof digest)) return nullptr;
    return LoadLibraryExW(name.c_str(), nullptr, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
}

// RFC 1952 with DEFLATE stored blocks, matching gzip compresslevel=0.
// Each block contains complete scanlines. Flip bottom-up RGBA while copying.
bool send_frame(int target, const bytes& pixels) {
    constexpr unsigned rows = 8;
    constexpr unsigned block_bytes = rows * stride;
    static_assert(block_bytes <= 65535 && height % rows == 0);
    uint32_t lookup[8][256]{};
    for (unsigned i = 0; i < 256; ++i) {
        uint32_t v = i;
        for (int bit = 0; bit < 8; ++bit) v = (v >> 1) ^ (v & 1 ? 0xedb88320u : 0);
        lookup[0][i] = v;
    }
    for (unsigned k = 1; k < 8; ++k) {
        for (unsigned i = 0; i < 256; ++i) {
            auto v = lookup[k-1][i];
            lookup[k][i] = (v >> 8) ^ lookup[0][v & 255];
        }
    }
    uint32_t crc = ~0u;
    bytes out;
    out.reserve(10 + (height / rows) * 5 + size + 16 + 8);
    auto writer = [&](const unsigned char* data, size_t count) {
        out.insert(out.end(), data, data + count);
        // Both the 16-byte header and each 7680-byte row contain whole words.
        for (size_t i = 0; i < count; i += 8) {
            uint32_t a{}, b{};
            std::memcpy(&a, data+i, 4);
            std::memcpy(&b, data+i+4, 4);
            a ^= crc;
            crc = lookup[7][a & 255] ^ lookup[6][a >> 8 & 255]
                ^ lookup[5][a >> 16 & 255] ^ lookup[4][a >> 24]
                ^ lookup[3][b & 255] ^ lookup[2][b >> 8 & 255]
                ^ lookup[1][b >> 16 & 255] ^ lookup[0][b >> 24];
        }
    };
    auto little = [&](uint32_t v, unsigned count) {
        for (unsigned i = 0; i < count; ++i) out.push_back(static_cast<unsigned char>(v >> (8*i)));
    };
    out.insert(out.end(), {31,139,8,0,0,0,0,0,0,255});
    const uint32_t header[] = {width, height, 1, 1};
    for (unsigned row = 0; row < height; row += rows) {
        const unsigned n = block_bytes + (row == 0 ? sizeof(header) : 0u);
        out.push_back(row + rows == height ? 1 : 0);
        little(n, 2);
        little(~n, 2);
        if (!row) writer(reinterpret_cast<const unsigned char*>(header), sizeof(header));
        for (unsigned i = 0; i < rows; ++i) writer(&pixels[(height - 1 - row - i) * stride], stride);
    }
    little(~crc, 4);
    little(size + sizeof(header), 4);
    return _write(target, out.data(), unsigned(out.size())) == int(out.size());
}

bool take_frame(unsigned int expected, bytes& pixels) {
    wchar_t folder[MAX_PATH]{};
    if (FAILED(SHGetFolderPathW(nullptr, CSIDL_PROGRAM_FILES, nullptr, SHGFP_TYPE_CURRENT, folder))) return false;
    std::wstring root = std::wstring(folder) + LR"(\Netease\MuMuPlayer-12.0)";
    HMODULE lib = renderer(root);
    if (!lib) return false;
    using Connect = int (*)(const wchar_t*, int);
    using Disconnect = void (*)(int);
    using Display = int (*)(int,const char*,int);
    using Read = int (*)(int,unsigned,int,int*,int*,unsigned char*);
#pragma warning(push)
#pragma warning(disable:4191)
    auto connect = reinterpret_cast<Connect>(GetProcAddress(lib, "nemu_connect"));
    auto disconnect = reinterpret_cast<Disconnect>(GetProcAddress(lib, "nemu_disconnect"));
    auto display = reinterpret_cast<Display>(GetProcAddress(lib, "nemu_get_display_id"));
    auto capture = reinterpret_cast<Read>(GetProcAddress(lib, "nemu_capture_display"));
#pragma warning(pop)
    if (!connect || !disconnect || !display || !capture) return false;
    int instance = connect(root.c_str(), 0);
    if (instance <= 0) return false;
    auto bound = [&] {return display(instance, "com.bilibili.priconne", 0) == int(expected);};
    auto read = [&](int n, unsigned char* dest) {
        int w{}, h{};
        return capture(instance, expected, n, &w, &h, dest) == 0 && w == width && h == height;
    };
    bool valid = bound() && read(0, nullptr) && read(size, pixels.data()) && bound();
    disconnect(instance);
    return valid;
}
}  // namespace

int main(int argc, char** argv) {
    unsigned display{}, pid{};
    uint64_t birth{};
    if (argc != 4 || !positive(argv[1], display) || display > 255 ||
        !positive(argv[2], pid) || !positive(argv[3], birth)) return 1;
    Handle process{OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, FALSE, pid)};
    if (!process.h || !same_process(process.h, birth)) return 2;
    // The SDK writes diagnostics to stdout, including at disconnect.
    int output = _dup(1);
    FILE* ignored{};
    if (output < 0 || _setmode(output, _O_BINARY) < 0 || freopen_s(&ignored,"NUL","w",stdout)) return 3;
    bytes pixels(size);
    if (!take_frame(display, pixels) || !same_process(process.h, birth)) return 4;
    return send_frame(output, pixels) && _close(output) == 0 ? 0 : 5;
}
