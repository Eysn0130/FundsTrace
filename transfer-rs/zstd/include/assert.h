#pragma once
#ifndef NDEBUG
#error "The freestanding encoder is a release build"
#endif
#define assert(condition) ((void)0)
