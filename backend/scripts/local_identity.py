"""Loopback-only synthetic test identity server. Never use as a production identity provider."""
import argparse,json,time
from pathlib import Path
from http.server import HTTPServer,BaseHTTPRequestHandler
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives import serialization
import jwt


def generate(root,port):
    root.mkdir(parents=True,exist_ok=True)
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    public=json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()));public.update(kid='local-test-key',use='sig',alg='RS256')
    jwks={'keys':[public]};issuer=f'http://127.0.0.1:{port}'
    tokens={}
    for name,roles in {'writer':['maatitrace_ml_admin'],'reviewer':['maatitrace_label_reviewer','maatitrace_label_reader'],'reader':['maatitrace_label_reader']}.items():
        tokens[name]=jwt.encode({'iss':issuer,'aud':'maatitrace-ml','sub':'local-'+name,'exp':int(time.time())+3600,'iat':int(time.time()),'roles':roles},key,algorithm='RS256',headers={'kid':'local-test-key'})
    (root/'tokens.json').write_text(json.dumps(tokens));(root/'tokens.json').chmod(0o600)
    (root/'jwks.json').write_text(json.dumps(jwks))
    # No private key is persisted or exposed.
    return jwks


def main():
    p=argparse.ArgumentParser();p.add_argument('--directory',default='work/local_identity');p.add_argument('--port',type=int,default=8765);a=p.parse_args()
    data=json.dumps(generate(Path(a.directory),a.port)).encode()
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path!='/jwks.json':self.send_error(404);return
            self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        def log_message(self,*args):pass
    print(json.dumps({'event':'test_identity_ready','jwks_url':f'http://127.0.0.1:{a.port}/jwks.json','tokens_file':str(Path(a.directory)/'tokens.json')}),flush=True)
    HTTPServer(('127.0.0.1',a.port),Handler).serve_forever()

if __name__=='__main__':main()



