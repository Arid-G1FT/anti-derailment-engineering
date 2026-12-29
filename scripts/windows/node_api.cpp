// Load the stable Node-API from the current host. Python loads the same binary
// through its C entry point and does not require Node or Electron to be installed.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#define BUILDING_NODE_EXTENSION
#define NAPI_VERSION 8
#include <windows.h>
#include <node_api.h>
#include <memory>
#include <string>
#include "owner_review.h"

namespace {
template<class Fn> Fn entry(const char* name) {
    return reinterpret_cast<Fn>(GetProcAddress(GetModuleHandleW(nullptr), name));
}

#define HOST_API(name) const auto name##_fn = entry<decltype(&name)>(#name)
HOST_API(napi_create_function);
HOST_API(napi_get_cb_info);
HOST_API(napi_get_value_string_utf16);
HOST_API(napi_get_value_double);
HOST_API(napi_add_finalizer);
HOST_API(napi_set_named_property);
HOST_API(napi_create_string_utf8);
HOST_API(napi_create_async_work);
HOST_API(napi_create_promise);
HOST_API(napi_queue_async_work);
HOST_API(napi_cancel_async_work);
HOST_API(napi_delete_async_work);
HOST_API(napi_get_boolean);
HOST_API(napi_resolve_deferred);
#undef HOST_API

// The worker and the JS cancellation function may outlive each other.
// Only the JS thread accesses queued. The worker observes only the event.
struct Stop {
    HANDLE event = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    napi_async_work queued{};
    ~Stop() { if (event) CloseHandle(event); }
};
using Signal = std::shared_ptr<Stop>;

void NAPI_CDECL release(napi_env, void* data, void*) {
    delete static_cast<Signal*>(data);
}

napi_value NAPI_CDECL cancel(napi_env env, napi_callback_info info) {
    void* data = nullptr;
    if (napi_get_cb_info_fn(env, info, nullptr, nullptr, nullptr, &data) == napi_ok && data) {
        auto& stop = **static_cast<Signal*>(data);
        SetEvent(stop.event);
        // A running window sees the event. A pending request can finish
        // without waiting for an unrelated worker to leave the queue.
        if (auto work = stop.queued) {
            stop.queued = nullptr;
            napi_cancel_async_work_fn(env, work);
        }
    }
    return nullptr;
}

struct Request {
    std::wstring text, prompt;
    napi_async_work work{};
    napi_deferred result{};
    bool verified = false;
    ULONGLONG until = GetTickCount64();
    Signal stop = std::make_shared<Stop>();
};

bool copy(napi_env env, napi_value value, size_t limit, std::wstring& output) {
    size_t length = 0, copied = 0;
    if (napi_get_value_string_utf16_fn(env, value, nullptr, 0, &length) != napi_ok ||
        !length || length > limit) return false;
    std::u16string input(length + 1, 0);
    if (napi_get_value_string_utf16_fn(env, value, input.data(), input.size(), &copied) != napi_ok ||
        copied != length) return false;
    output.assign(input.begin(), input.begin() + length);
    return true;
}

void NAPI_CDECL execute(napi_env, void* data) {
    auto& r = *static_cast<Request*>(data);
    r.verified = ade_review_until(r.text.data(), r.text.size(), r.prompt.data(), r.prompt.size(),
                                  r.stop->event, r.until) == 1;
}

void NAPI_CDECL complete(napi_env env, napi_status status, void* data) {
    std::unique_ptr<Request> r(static_cast<Request*>(data));
    r->stop->queued = nullptr;
    if (!env) return;
    napi_value value = nullptr;
    bool approved = status == napi_ok && r->verified && GetTickCount64() < r->until &&
                    WaitForSingleObject(r->stop->event, 0) == WAIT_TIMEOUT;
    if (napi_get_boolean_fn(env, approved, &value) == napi_ok)
        napi_resolve_deferred_fn(env, r->result, value);
    napi_delete_async_work_fn(env, r->work);
}

napi_value NAPI_CDECL review(napi_env env, napi_callback_info info) {
    napi_value refused = nullptr;
    if (napi_get_boolean_fn(env, false, &refused) != napi_ok) return nullptr;
    try {
        size_t count = 4;
        double remaining = 0;
        napi_value args[4]{}, label{}, promise{}, stop{};
        auto r = std::make_unique<Request>();
        if (!r->stop->event || napi_get_cb_info_fn(env, info, &count, args, nullptr, nullptr) != napi_ok ||
            count != 3 || napi_get_value_double_fn(env, args[2], &remaining) != napi_ok ||
            !(remaining >= 1 && remaining <= 120000) || remaining != static_cast<unsigned>(remaining) ||
            !copy(env, args[0], 3200, r->text) || !copy(env, args[1], 200, r->prompt))
            return refused;
        r->until += static_cast<unsigned>(remaining);
        auto signal = std::make_unique<Signal>(r->stop);
        if (napi_create_function_fn(env, "cancel", NAPI_AUTO_LENGTH, cancel, signal.get(), &stop) != napi_ok ||
            napi_add_finalizer_fn(env, stop, signal.get(), release, nullptr, nullptr) != napi_ok)
            return refused;
        signal.release(); // The cancellation function's finalizer owns its reference.
        if (napi_create_string_utf8_fn(env, "ownerReview", NAPI_AUTO_LENGTH, &label) != napi_ok ||
            napi_create_promise_fn(env, &r->result, &promise) != napi_ok ||
            napi_set_named_property_fn(env, promise, "cancel", stop) != napi_ok ||
            napi_create_async_work_fn(env, nullptr, label, execute, complete, r.get(), &r->work) != napi_ok)
            return refused;
        if (napi_queue_async_work_fn(env, r->work) != napi_ok) {
            napi_delete_async_work_fn(env, r->work);
            return refused;
        }
        r->stop->queued = r->work;
        r.release(); // The completion callback now owns this request.
        return promise;
    } catch (...) { return refused; }
}
}  // namespace

NAPI_MODULE_INIT() {
    (void)exports;
    if (!napi_create_function_fn || !napi_get_cb_info_fn || !napi_get_value_string_utf16_fn ||
        !napi_get_value_double_fn || !napi_add_finalizer_fn || !napi_set_named_property_fn ||
        !napi_create_string_utf8_fn || !napi_create_async_work_fn || !napi_create_promise_fn ||
        !napi_queue_async_work_fn || !napi_cancel_async_work_fn ||
        !napi_delete_async_work_fn || !napi_get_boolean_fn ||
        !napi_resolve_deferred_fn) return nullptr;
    napi_value fn{};
    if (napi_create_function_fn(env, "review", NAPI_AUTO_LENGTH, review, nullptr, &fn) != napi_ok)
        return nullptr;
    return fn;
}
