#pragma once
#include <cstddef>

// The only affirmative path is a fresh, window-bound Windows Hello operation.
// No saved response, command-line switch, caller-supplied decision or fallback.
extern "C" __declspec(dllexport) int __cdecl ade_review(
    const wchar_t* text, std::size_t length, const wchar_t* prompt, std::size_t count) noexcept;
extern "C" __declspec(dllexport) int __cdecl ade_review_connected(
    const wchar_t* text, std::size_t length, const wchar_t* prompt, std::size_t count,
    void* cancelled, unsigned long long until, void* process, void* pipe) noexcept;
int ade_review_until(const wchar_t* text, std::size_t length, const wchar_t* prompt, std::size_t count,
                     void* cancelled, unsigned long long until) noexcept;
