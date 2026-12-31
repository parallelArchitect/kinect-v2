/* Modified for KinectTrace distribution, 2026: this notice was added. Earlier upstream changes to this file have not been independently established. */
// Portable Linux SHA-256 adapter using OpenSSL's accelerated EVP implementation.
// It loads libcrypto dynamically: no new CMake link dependency or fixed header ABI.
#ifndef KT_SHA256_NATIVE_HPP
#define KT_SHA256_NATIVE_HPP
#include <array>
#include <cstdint>
#include <cstddef>
#include <dlfcn.h>
#include <stdexcept>
namespace kt_sha256 {
class CryptoApi {
 public:
  using New = void* (*)();
  using Free = void (*)(void*);
  using Sha256 = const void* (*)();
  using Init = int (*)(void*,const void*,void*);
  using Update = int (*)(void*,const void*,size_t);
  using Final = int (*)(void*,unsigned char*,unsigned int*);
  void* lib=nullptr;
  New make=nullptr;
  Free free_ctx=nullptr;
  Sha256 sha256=nullptr;
  Init init=nullptr;
  Update update=nullptr;
  Final finish=nullptr;
  CryptoApi(){
    lib=dlopen("libcrypto.so.3", RTLD_NOW|RTLD_LOCAL);
    if(!lib)lib=dlopen("libcrypto.so",RTLD_NOW|RTLD_LOCAL);
    if(!lib)throw std::runtime_error("OpenSSL libcrypto required for SHA-256 evidence");
    make=reinterpret_cast<New>(dlsym(lib,"EVP_MD_CTX_new"));
    free_ctx=reinterpret_cast<Free>(dlsym(lib,"EVP_MD_CTX_free"));
    sha256=reinterpret_cast<Sha256>(dlsym(lib,"EVP_sha256"));
    init=reinterpret_cast<Init>(dlsym(lib,"EVP_DigestInit_ex"));
    update=reinterpret_cast<Update>(dlsym(lib,"EVP_DigestUpdate"));
    finish=reinterpret_cast<Final>(dlsym(lib,"EVP_DigestFinal_ex"));
    if(!make||!free_ctx||!sha256||!init||!update||!finish)
      throw std::runtime_error("OpenSSL EVP_SHA256 functions unavailable");
  }
  ~CryptoApi(){if(lib)dlclose(lib);}
  CryptoApi(const CryptoApi&)=delete;
  CryptoApi& operator=(const CryptoApi&)=delete;
};
inline CryptoApi& api(){static CryptoApi c;return c;}
class Context {
  void* ctx=nullptr;
 public:
  Context(){auto& c=api();ctx=c.make();if(!ctx || c.init(ctx,c.sha256(),nullptr)!=1)
    throw std::runtime_error("SHA-256 context initialization failed");}
  ~Context(){if(ctx)api().free_ctx(ctx);}
  Context(const Context&)=delete;
  Context& operator=(const Context&)=delete;
  void update(const void* p,size_t n){if(api().update(ctx,p,n)!=1)throw std::runtime_error("SHA-256 update failed");}
  std::array<uint8_t,32> finish(){std::array<uint8_t,32> d{};unsigned n=0;
    if(api().finish(ctx,d.data(),&n)!=1 || n!=32)
      throw std::runtime_error("SHA-256 finalization failed");
    return d;}
};
} // namespace kt_sha256
#endif
