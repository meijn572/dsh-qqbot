"""Optional offline BGE-small-zh-v1.5. Only accept the tested weights and vocabulary."""
from pathlib import Path
import hashlib
import json


class LocalBGE:
    version = "354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026"

    def __init__(self, folder):
        self.folder = Path(folder)
        self.loaded = False
        self.failed = False

    def load(self):
        import numpy as np
        from tokenizers import Tokenizer
        vocab = (self.folder/"tokenizer.json").read_bytes()
        weights = (self.folder/"model.safetensors").read_bytes()
        if hashlib.sha256(weights).hexdigest()!=self.version or hashlib.sha256(vocab).hexdigest()!=(
                "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26"):
            raise ValueError("unrecognized local BGE files")
        self.tokenizer = Tokenizer.from_str(vocab.decode())
        if not hasattr(self.tokenizer, "encode"):
            self.tokenizer = self.tokenizer.compile()
        offset = 8+int.from_bytes(weights[:8],"little")
        metadata = json.loads(weights[8:offset])
        self.w = {k:np.frombuffer(weights,np.float32,count=np.prod(m["shape"]),
                                  offset=offset+m["data_offsets"][0]).reshape(m["shape"])
                  for k,m in metadata.items() if m.get("dtype")=="F32"}
        self.loaded = True

    def encode(self, text, query):
        if self.failed:
            raise ValueError("local BGE unavailable")
        if not self.loaded:
            self.failed = True
            self.load()
            self.failed = False
        import numpy as np
        w = self.w
        tokens = self.tokenizer.encode(("为这个句子生成表示以用于检索相关文章：" if query else "")+text).ids
        if len(tokens)>512:
            tokens = tokens[:511]+[102]
        n = len(tokens)

        def norm(x,k):
            z = (x-x.mean(-1,keepdims=True))/np.sqrt(x.var(-1,keepdims=True)+1e-12)
            return z*w[k+".weight"]+w[k+".bias"]

        def dense(x,k):
            return x@w[k+".weight"].T+w[k+".bias"]

        def gelu(x):
            # Same A&S 7.1.26 approximation used by the offline encoder.
            z = np.abs(x)/np.sqrt(np.float32(2))
            t = 1/(1+.3275911*z)
            y = 1-(((((1.061405429*t-1.453152027)*t+1.421413741)*t-.284496736)*t+.254829592)*t)*np.exp(-z*z)
            return x*.5*(1+np.sign(x)*y)

        x = norm(w["embeddings.word_embeddings.weight"][tokens]+w["embeddings.position_embeddings.weight"][:n]
                 +w["embeddings.token_type_embeddings.weight"][0],"embeddings.LayerNorm")
        for i in range(4):
            p = f"encoder.layer.{i}."
            q,k,v = [dense(x,p+"attention.self."+s).reshape(n,8,64).transpose(1,0,2)
                     for s in ("query","key","value")]
            a = q@k.transpose(0,2,1)/8
            a = np.exp(a-a.max(-1,keepdims=True))
            h = ((a/a.sum(-1,keepdims=True))@v).transpose(1,0,2).reshape(n,512)
            x = norm(x+dense(h,p+"attention.output.dense"),p+"attention.output.LayerNorm")
            x = norm(x+dense(gelu(dense(x,p+"intermediate.dense")),p+"output.dense"),p+"output.LayerNorm")
        return x[0]
