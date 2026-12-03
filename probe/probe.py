"""Temporary probe: direct XRootD reading and checksum queries from inside the plan's container."""
import subprocess
import sys
import time
import traceback

EVGEN = ("root://dtn2304.jlab.org:8443//jlab-osdf-ro/eic/EPIC/volatile/EVGEN/DIS/NC/10x100/minQ2=1/"
         "pythia8NCDIS_10x100_minQ2=1_beamEffects_xAngle=-0.025_hiDiv_2.hepmc3.tree.root")
RECO = ("root://epicxrd1.sdcc.bnl.gov:1095//eic/EPIC//RECO/26.07.1/epic_craterlake/DIS/NC/10x100/minQ2=1/"
        "pythia8NCDIS_10x100_minQ2=1_beamEffects_xAngle=-0.025_hiDiv_1.0000.eicrecon.edm4eic.root")


def section(title):
    print(f"\n===== {title} =====", flush=True)


def attempt(label, function):
    start = time.time()
    try:
        result = function()
        print(f"[ok {time.time() - start:6.1f}s] {label}: {result}", flush=True)
        return result
    except Exception as error:
        print(f"[FAILED {time.time() - start:6.1f}s] {label}: {type(error).__name__}: {str(error)[:300]}", flush=True)
        traceback.print_exc(limit=2, file=sys.stdout)
        return None


def sh(command):
    done = subprocess.run(command, shell=True, capture_output=True, text=True)
    text = "\n".join(l for l in (done.stdout + done.stderr).splitlines() if "assword" not in l and "ecret" not in l)
    print(f"$ {command}\n[exit {done.returncode}] {text.strip()[:1500]}", flush=True)


section("server checksum queries")
for url in (EVGEN, RECO):
    server, path = url.split("//", 2)[1], "/" + url.split("//", 2)[2]
    sh(f"xrdfs {server} query checksum {path}")
    sh(f"xrdfs {server} stat {path}")


def python_stat(url):
    from XRootD import client
    from XRootD.client.flags import QueryCode
    server, path = url.split("//", 2)[1], "/" + url.split("//", 2)[2]
    fs = client.FileSystem("root://" + server)
    status, info = fs.stat(path)
    out = {"stat_ok": status.ok, "size": getattr(info, "size", None)}
    status, response = fs.query(QueryCode.CHECKSUM, path)
    out["checksum_ok"] = status.ok
    out["checksum"] = response.decode(errors="replace").strip("\x00 \n") if response else status.message
    return out


for url in (EVGEN, RECO):
    attempt(f"python stat+checksum {url.split('/')[2]}", lambda u=url: python_stat(u))

section("uproot over xrootd")
import uproot  # noqa: E402

print("uproot", uproot.__version__, "sources:", [n for n in dir(uproot.source.xrootd) if "Source" in n])
attempt("default handler", lambda: uproot.open(EVGEN)["hepmc3_tree"].num_entries)
attempt("XRootDSource", lambda: uproot.open(EVGEN, handler=uproot.source.xrootd.XRootDSource)["hepmc3_tree"].num_entries)
attempt("MultithreadedXRootDSource",
        lambda: uproot.open(EVGEN, handler=uproot.source.xrootd.MultithreadedXRootDSource)["hepmc3_tree"].num_entries)


def remote_pass(handler, limit):
    import numpy as np

    sys.path.insert(0, ".")
    from procyon import hepmc3
    from procyon.kinematics import inclusive_invariants

    n = 0
    q2min = np.inf
    with uproot.open(EVGEN, handler=handler) as file:
        tree = file[hepmc3.TREE]
        stop_at = min(limit, tree.num_entries)
        for start in range(0, stop_at, 100_000):
            stop = min(start + 100_000, stop_at)
            events = {k: tree[b].array(entry_start=start, entry_stop=stop, library="ak") for k, b in hepmc3.BRANCHES.items()}
            line = hepmc3.lepton_line(events, 11, 2212)
            inv = inclusive_invariants(line.beam_lepton, line.scattered_lepton, line.beam_hadron)
            n += len(inv.Q2)
            q2min = min(q2min, float(inv.Q2.min()))
    return n, q2min


attempt("remote pass, 200k events, XRootDSource", lambda: remote_pass(uproot.source.xrootd.XRootDSource, 200_000))
attempt("remote pass, whole file, XRootDSource", lambda: remote_pass(uproot.source.xrootd.XRootDSource, 10**9))

section("RECO over xrootd")


def reco():
    with uproot.open(RECO, handler=uproot.source.xrootd.XRootDSource) as file:
        tree = file["events"]
        names = ["MCParticles/MCParticles.PDG", "MCParticles/MCParticles.generatorStatus",
                 "MCParticles/MCParticles.momentum.x", "ReconstructedParticles/ReconstructedParticles.energy",
                 "ScatteredElectronsEMinusPz_objIdx/ScatteredElectronsEMinusPz_objIdx.index"]
        arrays = {n: tree[n].array(library="ak") for n in names}
        return tree.num_entries, {n.split("/")[-1]: int(sum(len(a) for a in arrays[n])) for n in names}


attempt("RECO five branches, all events", reco)

section("rucio catalogue")


def rucio_files():
    from rucio.client import Client

    files = list(Client().list_files("epic", "/RECO/26.07.1/epic_craterlake/DIS/NC/10x100/minQ2=1"))
    return len(files), {k: files[0][k] for k in ("scope", "name", "bytes", "adler32") if k in files[0]}, sorted(files[0])


attempt("rucio list_files", rucio_files)
