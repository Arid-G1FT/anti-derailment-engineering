// A local, transient owner prompt. The host rechecks its own state before committing.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <UserConsentVerifierInterop.h>
#include <winrt/Windows.Foundation.h>
#include <winrt/Windows.Security.Credentials.UI.h>
#include <algorithm>
#include <atomic>
#include <cstdlib>
#include <string>
#include <string_view>
#include <thread>
#include "owner_review.h"

namespace {
using namespace winrt;
using namespace Windows::Foundation;
using namespace Windows::Security::Credentials::UI;
constexpr int confirm_id = 71;
constexpr wchar_t title[] = L"防脱轨工程 · 只撤回一条限制";
constexpr wchar_t accept[] = L"核对这一条 · 使用 Windows Hello";
constexpr wchar_t window_class[] = L"ADE.LocalOwnerReview";
std::atomic_flag busy = ATOMIC_FLAG_INIT;

struct Lifetime {
    HANDLE cancelled;
    ULONGLONG until;
    HANDLE process{}, pipe{};

    bool active() const noexcept {
        if (GetTickCount64() >= until ||
            (cancelled && WaitForSingleObject(cancelled, 0) != WAIT_TIMEOUT)) return false;
        if (!process) return true;
        // A pipe handle can still report the correct server PID after the
        // reader disconnects. Probe without adding anything to the response.
        DWORD written = 0;
        return WaitForSingleObject(process, 0) == WAIT_TIMEOUT && WriteFile(pipe, "", 0, &written, nullptr);
    }
};

// The panel owns a dedicated thread. Windows can dispatch messages in a
// nested menu or move loop before control returns to Panel::live().
constexpr UINT_PTR expiry_id = 72;
struct WindowWatch {
    HWND window{};
    Lifetime request{};
};
thread_local WindowWatch watch{};

bool watch_request(HWND window, Lifetime request) noexcept {
    if (!window || !request.active() || !SetTimer(window, expiry_id, 50, nullptr)) return false;
    watch = {window, request};
    return true;
}

bool readable(std::wstring_view s, bool multiline) {
    bool visible = false;
    for (size_t i = 0; i < s.size(); ++i) {
        wchar_t c = s[i];
        if (multiline && c == L'\n') continue;
        if (c < 32 || (c >= 0x7f && c <= 0x9f) || c == 0xad || c == 0x61c ||
            (c >= 0x200b && c <= 0x200f) || (c >= 0x2028 && c <= 0x202e) ||
            (c >= 0x2060 && c <= 0x206f) || c == 0xfeff || c >= 0xfffe) return false;
        if (IS_HIGH_SURROGATE(c)) {
            ++i;
            if (i == s.size() || !IS_LOW_SURROGATE(s[i])) return false;
        } else if (IS_LOW_SURROGATE(c)) return false;
        if (c != L' ' && c != 0x3000 && c != 0xa0) visible = true;
    }
    return visible;
}

bool matches(HWND w, std::wstring_view expected) {
    if (!IsWindowVisible(w)) return false;
    std::wstring copy(expected.size() + 2, L'\0');
    int n = GetWindowTextW(w, copy.data(), static_cast<int>(copy.size()));
    return n > 0 && std::wstring_view(copy.data(), n) == expected;
}

LRESULT CALLBACK route(HWND w, UINT event, WPARAM wp, LPARAM lp) {
    if (watch.window == w) {
        if (event == WM_NCDESTROY) {
            watch = {};
        } else if ((event == WM_TIMER && wp == expiry_id) || event == WM_MOVING || event == WM_MENUSELECT) {
            if (!watch.request.active()) {
                // Disarm first. Ending a menu or releasing capture can itself dispatch messages.
                watch = {};
                KillTimer(w, expiry_id);
                EndMenu();
                HWND held = GetCapture();
                if (held && IsChild(w, held)) SendMessageW(held, WM_CANCELMODE, 0, 0);
                SendMessageW(w, WM_CANCELMODE, 0, 0);
                if (IsWindow(w)) DestroyWindow(w);
                return 0;
            }
            if (event == WM_TIMER) return 0;
        }
    }
    if (event == WM_COMMAND && HIWORD(wp) == BN_CLICKED && lp) {
        auto control = reinterpret_cast<HWND>(lp);
        if (LOWORD(wp) == IDCANCEL && GetDlgItem(w, IDCANCEL) == control) DestroyWindow(w);
        if (LOWORD(wp) == confirm_id && GetDlgItem(w, confirm_id) == control &&
            IsWindowEnabled(control) && GetForegroundWindow() == w)
            SetWindowLongPtrW(w, GWLP_USERDATA, 1);
        return 0;
    }
    return DefWindowProcW(w, event, wp, lp);
}

struct Panel {
    HWND w{}, text{}, button{}, cancel{};
    HINSTANCE module = GetModuleHandleW(nullptr);
    HFONT font{};
    ATOM registered{};
    std::wstring displayed;
    IAsyncOperation<UserConsentVerificationResult> verification{nullptr};

    ~Panel() {
        try {
            if (verification && verification.Status() == winrt::Windows::Foundation::AsyncStatus::Started) verification.Cancel();
        } catch (...) {}
        if (w && IsWindow(w)) DestroyWindow(w);
        if (font) DeleteObject(font);
        if (registered) UnregisterClassW(window_class, module);
    }

    bool open(std::wstring_view detail, Lifetime request) {
        USEROBJECTFLAGS flags{};
        DWORD bytes = 0;
        RECT desk{};
        NONCLIENTMETRICSW metrics{sizeof(NONCLIENTMETRICSW)};
        if (!GetUserObjectInformationW(GetProcessWindowStation(), UOI_FLAGS, &flags, sizeof flags, &bytes) ||
            !(flags.dwFlags & WSF_VISIBLE) ||
            !SystemParametersInfoW(SPI_GETWORKAREA, 0, &desk, 0) ||
            !SystemParametersInfoW(SPI_GETNONCLIENTMETRICS, sizeof metrics, &metrics, 0)) return false;
        font = CreateFontIndirectW(&metrics.lfMessageFont);
        int unit = std::max(14, std::abs(static_cast<int>(metrics.lfMessageFont.lfHeight)));
        int width = std::min<int>(desk.right - desk.left - 2 * unit, 48 * unit);
        int height = std::min<int>(desk.bottom - desk.top - 2 * unit, 32 * unit);
        if (!font || width < 34 * unit || height < 16 * unit) return false;
        WNDCLASSW cls{};
        cls.lpfnWndProc = route;
        cls.hInstance = module;
        cls.hbrBackground = GetSysColorBrush(COLOR_WINDOW);
        cls.lpszClassName = window_class;
        cls.hCursor = LoadCursorW(nullptr, IDC_ARROW);
        registered = RegisterClassW(&cls);
        if (!registered) return false;
        w = CreateWindowW(window_class, title, WS_CAPTION | WS_SYSMENU,
            (desk.left + desk.right - width) / 2, (desk.top + desk.bottom - height) / 2,
            width, height, nullptr, nullptr, module, nullptr);
        RECT area{};
        if (!w || !GetClientRect(w, &area)) return false;
        for (auto c : detail) {
            if (c == L'\n') displayed += L'\r';
            displayed += c;
        }
        int y = area.bottom - 4 * unit;
        text = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", displayed.c_str(),
            WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_VSCROLL | ES_MULTILINE | ES_READONLY,
            unit, unit, area.right - 2 * unit, y - 2 * unit, w, nullptr, module, nullptr);
        button = CreateWindowW(L"BUTTON", accept, WS_CHILD | WS_VISIBLE | WS_TABSTOP,
            unit, y, area.right - 10 * unit, 3 * unit, w, reinterpret_cast<HMENU>(static_cast<INT_PTR>(confirm_id)), module, nullptr);
        cancel = CreateWindowW(L"BUTTON", L"取消", WS_CHILD | WS_VISIBLE | WS_TABSTOP,
            area.right - 8 * unit, y, 7 * unit, 3 * unit, w, reinterpret_cast<HMENU>(static_cast<INT_PTR>(IDCANCEL)), module, nullptr);
        if (!text || !button || !cancel || !watch_request(w, request)) return false;
        for (HWND child : {text, button, cancel})
            SendMessageW(child, WM_SETFONT, reinterpret_cast<WPARAM>(font), TRUE);
        ShowWindow(w, SW_SHOWNORMAL);
        SetFocus(cancel);
        return true;
    }

    bool live() const {
        MSG m{};
        for (unsigned n = 0; PeekMessageW(&m, nullptr, 0, 0, PM_REMOVE); ++n) {
            if (n == 128 || m.message == WM_QUIT || m.message == WM_ENDSESSION ||
                (m.message == WM_KEYDOWN && m.wParam == VK_ESCAPE)) return false;
            if (!IsDialogMessageW(w, &m)) {
                TranslateMessage(&m);
                DispatchMessageW(&m);
            }
        }
        return !IsIconic(w) && matches(w, title) && matches(text, displayed) &&
               matches(button, accept) && matches(cancel, L"取消");
    }

    bool ask(std::wstring_view detail, std::wstring_view prompt, Lifetime request) {
        const auto active = [&] { return request.active(); };
        if (!active() || !open(detail, request)) return false;
        while (active() && live()) {
            if (!verification && GetWindowLongPtrW(w, GWLP_USERDATA) == 1) {
                EnableWindow(button, FALSE);
                const hstring message{prompt};
                auto api = get_activation_factory<UserConsentVerifier, IUserConsentVerifierInterop>();
                if (!active()) return false;
                check_hresult(api->RequestVerificationForWindowAsync(w, static_cast<HSTRING>(get_abi(message)),
                    guid_of<decltype(verification)>(), put_abi(verification)));
                if (!verification) return false;
            }
            if (verification && verification.Status() != winrt::Windows::Foundation::AsyncStatus::Started)
                return verification.Status() == winrt::Windows::Foundation::AsyncStatus::Completed &&
                    verification.GetResults() == UserConsentVerificationResult::Verified &&
                    live() && active();
            if (MsgWaitForMultipleObjects(0, nullptr, FALSE, 50, QS_ALLINPUT) == WAIT_FAILED) return false;
        }
        return false;
    }
};

int review(const wchar_t* text, size_t length, const wchar_t* prompt, size_t count,
           Lifetime request) noexcept {
    if (!text || !prompt || !length || !count || length > 3200 || count > 200 ||
        !readable({text, length}, true) || !readable({prompt, count}, false) || busy.test_and_set())
        return 0;
    int allowed = 0;
    // Keep the host's COM apartment and message queue untouched.
    try {
        std::thread ui([&] {
            try { winrt::init_apartment(apartment_type::multi_threaded); }
            catch (...) { return; }
            try {
                if (Panel{}.ask({text, length}, {prompt, count}, request)) allowed = 1;
            } catch (...) { allowed = 0; }
            winrt::uninit_apartment();
        });
        ui.join();
    } catch (...) { allowed = 0; }
    busy.clear();
    return allowed;
}
}  // namespace

extern "C" int __cdecl ade_review(const wchar_t* text, size_t length,
                                 const wchar_t* prompt, size_t count) noexcept {
    return review(text, length, prompt, count, {nullptr, GetTickCount64() + 120000});
}

extern "C" int __cdecl ade_review_connected(const wchar_t* text, size_t length,
                                           const wchar_t* prompt, size_t count, void* cancelled,
                                           unsigned long long until, void* process, void* pipe) noexcept {
    const auto now = GetTickCount64();
    if (!cancelled || !process || !pipe || until <= now || until - now > 120000) return 0;
    return review(text, length, prompt, count, {cancelled, until, process, pipe});
}

// In-process async work must keep the preview's original time budget.
int ade_review_until(const wchar_t* text, size_t length, const wchar_t* prompt, size_t count,
                     void* cancelled, unsigned long long until) noexcept {
    if (!cancelled || until <= GetTickCount64()) return 0;
    return review(text, length, prompt, count, {cancelled, until});
}
