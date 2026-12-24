"""进程级共享限流器，供各端点复用同一套计数与存储。"""
from slowapi import Limiter
from slowapi.util import get_remote_address

limiter = Limiter(key_func=get_remote_address)
