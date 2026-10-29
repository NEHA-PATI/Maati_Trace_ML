"""Immutable content addressed storage. Local and S3 use the same object identities."""
from pathlib import Path
from urllib.parse import urlsplit,unquote
import hashlib
import json
import os
import tempfile
import boto3
from botocore.exceptions import ClientError


def sha256(path):
    d=hashlib.sha256()
    with Path(path).open('rb') as s:
        for b in iter(lambda:s.read(8*1024**2),b''):d.update(b)
    return d.hexdigest()


def local_path(uri):
    u=urlsplit(uri)
    if u.scheme!='file' or u.netloc not in ('','localhost'):raise ValueError('FILE_URI_REQUIRED')
    p=unquote(u.path)
    if os.name=='nt' and len(p)>2 and p[0]=='/' and p[2]==':':p=p[1:]
    return Path(p).resolve()


def allowed(uri,roots):
    u=urlsplit(uri)
    if u.query or u.fragment or u.username or u.password:raise ValueError('UNSAFE_URI')
    for root in roots:
        r=urlsplit(root)
        if u.scheme==r.scheme=='file' and local_path(uri).is_relative_to(local_path(root)):return
        if u.scheme==r.scheme=='s3' and u.netloc==r.netloc:
            prefix=r.path.rstrip('/')+'/'
            if u.path.startswith(prefix) and not any(p in ('.','..') for p in u.path.split('/')):return
    raise ValueError('URI_OUTSIDE_ALLOWED_ROOTS')


def read_bytes(uri,limit,roots):
    allowed(uri,roots)
    u=urlsplit(uri)
    stream=local_path(uri).open('rb') if u.scheme=='file' else boto3.client('s3').get_object(Bucket=u.netloc,Key=u.path.lstrip('/'))['Body']
    try:
        value=stream.read(limit+1)
        if len(value)>limit:raise ValueError('OBJECT_TOO_LARGE')
        return value
    finally:stream.close()


def read_json(uri,roots,expected=None):
    data=read_bytes(uri,16*1024**2,roots)
    if expected and hashlib.sha256(data).hexdigest()!=expected:raise ValueError('METADATA_CHECKSUM_MISMATCH')
    return json.loads(data)


def fetch(asset,directory,roots):
    allowed(asset.uri,roots)
    target=Path(directory)/(asset.sha256+'.tif')
    if target.exists() and target.stat().st_size==asset.bytes and sha256(target)==asset.sha256:return target
    u=urlsplit(asset.uri)
    stream=local_path(asset.uri).open('rb') if u.scheme=='file' else boto3.client('s3').get_object(Bucket=u.netloc,Key=u.path.lstrip('/'))['Body']
    n=0
    try:
        with target.open('wb') as dst:
            while block:=stream.read(8*1024**2):
                n+=len(block)
                if n>asset.bytes:raise ValueError('INPUT_SIZE_MISMATCH')
                dst.write(block)
        if n!=asset.bytes or sha256(target)!=asset.sha256:raise ValueError('INPUT_CHECKSUM_MISMATCH')
    except Exception:
        target.unlink(missing_ok=True);raise
    finally:stream.close()
    return target


class Store:
    def __init__(self,root):
        self.root=root.rstrip('/')
        if urlsplit(root).scheme not in ('file','s3'):raise ValueError('STORE_URI_REQUIRED')
    def uri(self,key):
        if key.startswith('/') or any(p in ('','..','.') for p in key.split('/')):raise ValueError('BAD_OBJECT_KEY')
        return self.root+'/'+key
    def put(self,path):
        path=Path(path);sha=sha256(path);key='objects/'+sha[:2]+'/'+sha+path.suffix
        uri=self.uri(key);u=urlsplit(uri)
        if u.scheme=='file':
            target=local_path(uri);target.parent.mkdir(parents=True,exist_ok=True)
            if not target.exists():
                import shutil,uuid
                tmp=target.with_name('.upload-'+uuid.uuid4().hex)
                shutil.copyfile(path,tmp)
                try:os.link(tmp,target)
                except FileExistsError:pass
                finally:tmp.unlink(missing_ok=True)
            if sha256(target)!=sha:raise ValueError('IMMUTABLE_OBJECT_CONFLICT')
        else:
            client=boto3.client('s3')
            try:
                with path.open('rb') as body:client.put_object(Bucket=u.netloc,Key=u.path.lstrip('/'),Body=body,IfNoneMatch='*',Metadata={'sha256':sha})
            except ClientError as exc:
                if exc.response['Error']['Code'] not in ('412','PreconditionFailed'):raise
                head=client.head_object(Bucket=u.netloc,Key=u.path.lstrip('/'))
                if head.get('Metadata',{}).get('sha256')!=sha or head['ContentLength']!=path.stat().st_size:raise ValueError('IMMUTABLE_OBJECT_CONFLICT') from exc
        return dict(id=sha,uri=uri,sha256=sha,bytes=path.stat().st_size)
    def verify(self,obj):
        from .contracts import Asset
        with tempfile.TemporaryDirectory() as d:fetch(Asset(uri=obj['uri'],sha256=obj['sha256'],bytes=obj['bytes']),d,[self.root])
    def delete(self,obj):
        # Only catalog-controlled GC calls this, after references are checked under the catalog lock.
        allowed(obj['uri'],[self.root]);u=urlsplit(obj['uri'])
        if u.scheme=='file':local_path(obj['uri']).unlink(missing_ok=True)
        else:boto3.client('s3').delete_object(Bucket=u.netloc,Key=u.path.lstrip('/'))


def cached_fetch(asset,directory,roots):
    """Private worker-local immutable cache. Revalidate cache on metadata changes.
    Cache directories must not be writable by users or unrelated processes.
    """
    allowed(asset.uri,roots)
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    path=directory/(asset.sha256+'.tif');receipt=directory/(asset.sha256+'.verified.json')
    if path.exists() and receipt.exists():
        r=json.loads(receipt.read_text());st=path.stat()
        if r=={'sha256':asset.sha256,'bytes':asset.bytes,'mtime_ns':st.st_mtime_ns} and st.st_size==asset.bytes:return path
        if st.st_size==asset.bytes and sha256(path)==asset.sha256:
            receipt.write_text(json.dumps({'sha256':asset.sha256,'bytes':asset.bytes,'mtime_ns':st.st_mtime_ns}));return path
    import shutil,uuid
    if shutil.disk_usage(directory).free<asset.bytes+1024**3:raise ValueError('SOURCE_CACHE_DISK_BUDGET')
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        source=fetch(asset,tmp,roots)
        os.replace(source,path)
    info={'sha256':asset.sha256,'bytes':asset.bytes,'mtime_ns':path.stat().st_mtime_ns}
    tmp_receipt=receipt.with_name(receipt.name+'.'+uuid.uuid4().hex)
    tmp_receipt.write_text(json.dumps(info));os.replace(tmp_receipt,receipt)
    return path


