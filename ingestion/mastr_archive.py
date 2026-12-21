"""Read the PV, storage and catalog members of a versioned public MaStR ZIP."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile


class ZipRanges:
    """Expose the central directory and one local member at their ZIP offsets."""

    def __init__(self, total, tail, offset=0, member=b""):
        self.total, self.tail = total, tail
        self.offset, self.member = offset, member
        self.position = 0

    def seek(self, offset, whence=0):
        self.position = (0, self.position, self.total)[whence] + offset
        return self.position

    def tell(self):
        return self.position

    def seekable(self):
        return True

    def read(self, size=-1):
        for start, data in ((self.total - len(self.tail), self.tail), (self.offset, self.member)):
            if start <= self.position < start + len(data):
                idx = self.position - start
                result = data[idx:] if size < 0 else data[idx:idx + size]
                self.position += len(result)
                return result
        if self.position == self.total or size == 0:
            return b""
        raise ValueError(f"Uncached ZIP position {self.position}")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def range_read(url, start, end, folder, tag, total=None, etag=None):
    """Fetch one public byte range and reject mismatched or full-file responses."""
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        path = Path(temp)
        args = ["curl", "--disable", "-4", "--http1.1", "-fSs", "--retry", "4", "--retry-all-errors", "--retry-delay", "2",
                "--connect-timeout", "18", "--max-time", "180", "--range", f"{start}-{end}",
                "--max-filesize", str(end-start+1), "-D", str(path/"headers"), "-o", str(path/"bytes")]
        if etag:
            args += ["--header", f"If-Match: {etag}"]
        subprocess.run(args + [url], check=True)
        headers = (path/"headers").read_text(encoding="iso-8859-1").splitlines()
        ranges = [s for s in headers if s.lower().startswith("content-range:")]
        if not ranges:
            raise ValueError(f"No Content-Range for {tag}")
        got = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", ranges[-1].split(":",1)[1].strip())
        actual_etag = next((s.split(":",1)[1].strip() for s in reversed(headers) if s.lower().startswith("etag:")), None)
        if not got:
            raise ValueError(f"Invalid Content-Range for {tag}")
        a,b,length = map(int, got.groups())
        raw = (path/"bytes").read_bytes()
        if (a,b,len(raw)) != (start,end,end-start+1) or (total is not None and length != total) or (etag is not None and actual_etag != etag):
            raise ValueError(f"Range or version mismatch for {tag}")
        return raw, length, actual_etag


def get_head(url):
    r = subprocess.run(["curl","--disable","-4","--http1.1","--retry","3","--retry-all-errors","-fSsI","--max-time","25",url], check=True, capture_output=True, text=True)
    total = int(re.findall(r"^Content-Length:\s*(\d+)",r.stdout,re.I|re.M)[-1])
    etag = re.findall(r"^etag:\s*(.+)",r.stdout,re.I|re.M)[-1].strip()
    return total,etag


def download(url, folder, threads, family):
    folder.mkdir(parents=True,exist_ok=True)
    total,etag=get_head(url)
    tail_path=folder/"zip_tail.bin"
    tail_start=total-131072
    tail,_,_=range_read(url,tail_start,total-1,folder,"directory",total,etag)
    with zipfile.ZipFile(ZipRanges(total,tail)) as z:
        all_members=sorted(z.infolist(),key=lambda i:i.header_offset)
        directory_offset = z.start_dir
    selected=[]
    pattern = (r'AnlagenStromSpeicher(?:_\d+)?\.xml' if family == 'storage-assets'
               else r'(?:EinheitenSolar|EinheitenStromSpeicher)(?:_\d+)?\.xml|Katalogwerte\.xml')
    for i, member in enumerate(all_members):
        if re.fullmatch(pattern,member.filename,re.I):
            next_offset = all_members[i+1].header_offset if i+1 < len(all_members) else directory_offset
            selected.append(dict(name=member.filename, offset=member.header_offset,
                end=next_offset-1, crc=member.CRC,
                compressed=member.compress_size, expanded=member.file_size))
    if not selected or (family == "units" and len({re.split(r"[_\.]",i["name"])[0] for i in selected}) != 3):
        raise ValueError("MaStR ZIP is missing required members")
    inventory={"archive_url":url,"archive_size_bytes":total,"archive_etag":etag,
               "zip_tail_sha256":sha256(tail),"members":selected}
    previous = folder / "inventory.json"
    if previous.is_file() and json.loads(previous.read_text(encoding="utf-8")) != inventory:
        raise ValueError("ZIP identity changed. Use a fresh cache.")
    tail_path.write_bytes(tail)
    (folder/"inventory.json").write_text(json.dumps(inventory,indent=2)+"\n",encoding="utf-8")
    print(f"MaStR: {len(selected)} selected members, {sum(m['compressed'] for m in selected):,} compressed bytes",flush=True)

    def one(spec):
        path=folder/(spec["name"]+".range")
        digest=path.with_suffix(".sha256")
        size=spec["end"]-spec["offset"]+1
        if path.is_file() and digest.is_file() and len(old:=path.read_bytes())==size and digest.read_text(encoding="utf-8").strip()==sha256(old):
            return
        data,_,_=range_read(url,spec["offset"],spec["end"],folder,spec["name"],total,etag)
        tmp=path.with_suffix(".staged")
        tmp.write_bytes(data)
        tmp.replace(path)
        digest.write_text(sha256(data)+"\n",encoding="utf-8")

    with ThreadPoolExecutor(max_workers=threads) as pool:
        futures=[pool.submit(one,s) for s in selected]
        failures=[]
        for i, future in enumerate(as_completed(futures),1):
            try:
                future.result()
            except Exception as exc:
                failures.append(str(exc))
                print(f"Range failed: {exc}",flush=True)
            if i==len(selected) or i%10==0:
                print(f"MaStR download: {i}/{len(selected)} accounted for, failures={len(failures)}",flush=True)
        if failures:
            raise RuntimeError(f"{len(failures)} ranges failed; verified ranges remain cached")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url",required=True)
    p.add_argument("--cache",type=Path,required=True)
    p.add_argument("--threads",type=int,choices=(1,2,3),default=3)
    p.add_argument('--family',choices=('units','storage-assets'),default='units')
    a=p.parse_args()
    download(a.url,a.cache,a.threads,a.family)
