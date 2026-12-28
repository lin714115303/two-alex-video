"""只读核验单个成片。成功也只表示文件检查通过，不能代替普通目录列表确认。"""
import argparse
import json
from pathlib import Path
import stat

from media_common import digest
from platform_support import cli_errors,environment


def flag_issues(info):
    issues=[]
    if getattr(info,'st_flags',0) & getattr(stat,'UF_HIDDEN',0x8000):
        issues.append('UF_HIDDEN')
    attrs=getattr(info,'st_file_attributes',0)
    for bit,label in ((2,'HIDDEN'),(4,'SYSTEM'),(1024,'REPARSE_POINT')):
        if attrs & bit:issues.append(label)
    return issues


def verify(render, final):
    src=Path(render).expanduser().absolute()
    dst=Path(final).expanduser().absolute()
    s=src.stat()
    d=dst.lstat()
    if not stat.S_ISREG(d.st_mode) or dst.is_symlink() or dst.suffix.lower()!='.mp4' or not d.st_size:
        raise ValueError('成片必须是非空普通 MP4，禁止软链接')
    if src.samefile(dst) or d.st_nlink!=1:
        raise ValueError('成片不是独立副本，禁止硬链接或原地交付')
    for path in (dst,*dst.parents):
        if path.name.startswith('.') or flag_issues(path.lstat()):
            raise ValueError(f'请检查隐藏/系统属性、重解析点或点开头目录 {path} {flag_issues(path.lstat())}')
    sha=digest(src)
    if sha!=digest(dst):raise ValueError('成片与已验收渲染文件内容不同')
    for path,prior in ((src,s),(dst,d)):
        now=path.stat()
        if not path.is_file() or (now.st_ino,now.st_mtime_ns,now.st_size)!=(prior.st_ino,prior.st_mtime_ns,prior.st_size):
            raise ValueError('检查期间文件发生变化，请重查')
    return dict(system=environment(),render=str(src),file=str(dst),sha256=sha,device=d.st_dev,
                inode=d.st_ino,links=d.st_nlink,flags=getattr(d,'st_flags',None),
                attributes=getattr(d,'st_file_attributes',None),file_check='passed',visibility='pending',
                note='逐个核对原片文件名，在接收端普通目录列表确认；WSL 不能代查 Windows 属性。')


if __name__=='__main__':
    cli_errors()
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('render')
    p.add_argument('final')
    a=p.parse_args()
    print(json.dumps(verify(a.render,a.final),ensure_ascii=False,indent=2))
