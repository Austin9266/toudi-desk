# -*- coding: utf-8 -*-
"""macOS 登录钥匙串（Security.framework）。密钥不进命令行参数、不写文件。"""
import ctypes as C
import platform
import threading

class CredentialError(ValueError):
    pass

class Keychain:
    def __init__(self, service, account='api-key'):
        if platform.system() != 'Darwin':
            raise CredentialError('钥匙串仅支持 macOS，请选择“仅本次使用”。')
        self.service, self.account = service, account
        self.cf = C.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
        self.sec = C.CDLL('/System/Library/Frameworks/Security.framework/Security')
        for lib, name, args, rest in [
            (self.cf,'CFStringCreateWithCString',[C.c_void_p,C.c_char_p,C.c_uint32],C.c_void_p),
            (self.cf,'CFDataCreate',[C.c_void_p,C.c_void_p,C.c_long],C.c_void_p),
            (self.cf,'CFDictionaryCreateMutable',[C.c_void_p,C.c_long,C.c_void_p,C.c_void_p],C.c_void_p),
            (self.cf,'CFDictionarySetValue',[C.c_void_p,C.c_void_p,C.c_void_p],None),
            (self.cf,'CFRelease',[C.c_void_p],None),
            (self.cf,'CFDataGetLength',[C.c_void_p],C.c_long),
            (self.cf,'CFDataGetBytePtr',[C.c_void_p],C.c_void_p),
            (self.sec,'SecItemCopyMatching',[C.c_void_p,C.POINTER(C.c_void_p)],C.c_int32),
            (self.sec,'SecItemAdd',[C.c_void_p,C.c_void_p],C.c_int32),
            (self.sec,'SecItemUpdate',[C.c_void_p,C.c_void_p],C.c_int32),
            (self.sec,'SecItemDelete',[C.c_void_p],C.c_int32),
        ]:
            fn=getattr(lib,name);fn.argtypes=args;fn.restype=rest

    def symbol(self, name):
        return C.c_void_p.in_dll(self.cf if name.startswith('kCF') else self.sec,name).value

    def query(self, values):
        refs=[]
        d=self.cf.CFDictionaryCreateMutable(None,0,None,None)
        refs.append(d)
        for k,v in values.items():
            if isinstance(v,bytes):
                val=self.cf.CFDataCreate(None,v,len(v));refs.append(val)
            elif isinstance(v,str) and not v.startswith('kSec'):
                val=self.cf.CFStringCreateWithCString(None,v.encode(),0x08000100);refs.append(val)
            else:
                val=self.symbol('kCFBooleanTrue' if v is True else 'kCFBooleanFalse' if v is False else v)
            self.cf.CFDictionarySetValue(d,self.symbol(k),val)
        return d,refs

    def base(self):
        return {'kSecClass':'kSecClassGenericPassword','kSecAttrService':self.service,'kSecAttrAccount':self.account,'kSecAttrSynchronizable':False}

    def release(self,refs):
        for p in refs:self.cf.CFRelease(p)

    def _error(self,code):
        raise CredentialError('无法访问 macOS 钥匙串（状态 %s）。请解锁钥匙串并允许本程序访问，或选择“仅本次使用”。' % code)

    def exists(self):
        q,refs=self.query(self.base())
        try:
            code=self.sec.SecItemCopyMatching(q,None)
            if code == -25300:return False
            if code:self._error(code)
            return True
        finally:self.release(refs)

    def get(self):
        q,refs=self.query(dict(self.base(),kSecReturnData=True))
        out=C.c_void_p()
        try:
            code=self.sec.SecItemCopyMatching(q,C.byref(out))
            if code == -25300:return None
            if code:self._error(code)
            return C.string_at(self.cf.CFDataGetBytePtr(out),self.cf.CFDataGetLength(out)).decode()
        finally:
            if out.value:self.cf.CFRelease(out)
            self.release(refs)

    def set(self,key):
        q,refs=self.query(self.base());v,vrefs=self.query({'kSecValueData':key.encode()})
        try:
            code=self.sec.SecItemUpdate(q,v)
            if code == -25300:
                a,arefs=self.query(dict(self.base(),kSecValueData=key.encode()))
                try:code=self.sec.SecItemAdd(a,None)
                finally:self.release(arefs)
            if code:self._error(code)
        finally:self.release(refs);self.release(vrefs)

    def delete(self):
        q,refs=self.query(self.base())
        try:
            code=self.sec.SecItemDelete(q)
            if code not in (0,-25300):self._error(code)
        finally:self.release(refs)

class Credentials:
    def __init__(self, factory=Keychain):
        self.factory=factory
        self.session=None
        self.lock=threading.RLock()
    def status(self):
        with self.lock:
            if self.session:return {'configured':True,'storage':'session'}
            try:return {'configured':self.factory().exists(),'storage':'keychain'}
            except CredentialError:return {'configured':False,'storage':'unavailable'}
    def get(self):
        with self.lock:
            key=self.session or self.factory().get()
            if not key:raise CredentialError('请先在 API 设置中填写密钥。')
            return key
    def save(self,key,storage):
        if not isinstance(key,str) or not 8<=len(key.strip())<=512 or any(c.isspace() for c in key.strip()):
            raise CredentialError('API Key 格式不正确，请重新粘贴。')
        if storage not in ('keychain','session'):raise CredentialError('请选择密钥保存方式。')
        key=key.strip()
        with self.lock:
            if storage=='keychain':self.factory().set(key);self.session=None
            else:self.session=key
        return self.status()
    def delete(self):
        with self.lock:
            self.session=None
            self.factory().delete()
        return self.status()

CREDENTIALS=Credentials()
