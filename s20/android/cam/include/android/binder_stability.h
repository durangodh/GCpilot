// The binder stability calls the AIDL-generated code (--stability=vintf) makes, for a program built with the public
// NDK: libbinder_ndk.so on the phone has them, its NDK stub does not (they are for system and vendor code).
// AIBinder_markVintfStability is defined in binder_shim.cc, which looks the phone's own up at run time.
#pragma once
#include <android/binder_ibinder.h>

__BEGIN_DECLS
enum { FLAG_PRIVATE_LOCAL = 0 };  // a system process (the platform's own value for system code)
void AIBinder_markVintfStability(AIBinder* binder);
__END_DECLS
