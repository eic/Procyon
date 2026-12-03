"""One-off probe of the campaign files a draft plan refers to. Not analysis code; removed after use."""

import re
import subprocess
import sys
import traceback

SERVER = "root://dtn2304.jlab.org:8443"
BASE = "/jlab-osdf-ro/eic/EPIC/volatile"
EVGEN = "EVGEN/DIS/NC/10x100/minQ2={q}"
RECO = "RECO/26.07.1/epic_craterlake/DIS/NC/10x100/minQ2={q}"
THRESHOLDS = (1, 10, 100, 1000)
N = 5000
N_EVGEN = 30000


def section(title):
    print(f"\n===== {title} =====", flush=True)


def attempt(function, *args):
    try:
        return function(*args)
    except Exception:
        traceback.print_exc(file=sys.stdout)
        sys.stdout.flush()
        return None


def sh(command):
    done = subprocess.run(command, shell=True, capture_output=True, text=True)
    return done.returncode, (done.stdout + done.stderr).strip()


def listing(path):
    """Return [(size, full path)] of the regular files directly in a remote directory."""
    code, out = sh(f"xrdfs {SERVER} ls -l -R {BASE}/{path}")
    files = []
    if code != 0:
        print(f"ls failed for {path}: {out[-400:]}")
        return files
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and not parts[0].startswith("d"):
            sizes = [p for p in parts[:-1] if p.isdigit()]
            files.append((int(sizes[-1]) if sizes else -1, parts[-1]))
    return files


def versions():
    section("versions")
    for command in (
        "python3 --version", "snakemake --version", "root-config --version", "eicrecon --version",
        "xrdcp --version", "rucio --version", "which python3 snakemake xrdcp root eicrecon",
        "python3 -m pip list 2>/dev/null | grep -i -E "
        "'^(uproot|awkward|numpy|scipy|pyyaml|vector|hist|boost-histogram|pandas|matplotlib|pytest|ruff|"
        "fsspec|fsspec-xrootd|xrootd|pyhepmc|particle|iminuit|numba|podio|snakemake)[ =-]'",
        "nproc; free -g | sed -n 2p; df -h /work | tail -1",
    ):
        print(f"$ {command}\n{sh(command)[1]}", flush=True)


def directories():
    section("directories")
    chosen = {}
    for kind, template in (("evgen", EVGEN), ("reco", RECO)):
        for q in THRESHOLDS:
            files = listing(template.format(q=q))
            total = sum(size for size, _ in files)
            names = sorted(name for _, name in files)
            suffixes = sorted({re.sub(r"^.*?(\.[A-Za-z0-9.]+)$", r"\1", n.rsplit("/", 1)[-1]) for n in names})[:6]
            print(f"{kind} minQ2={q}: {len(files)} files, {total / 1e9:.2f} GB, suffix samples {suffixes}")
            for name in names[:2] + names[-1:]:
                print("   ", name)
            usable = sorted((size, name) for size, name in files if size > 1_000_000 and name.endswith(".root"))
            if usable:
                chosen[(kind, q)] = usable[0]
                print(f"    smallest: {usable[0][0] / 1e6:.1f} MB, largest: {usable[-1][0] / 1e6:.1f} MB")
        code, out = sh(f"xrdfs {SERVER} ls {BASE}/{template.format(q=1).rsplit('/', 1)[0]}")
        print(f"siblings of {kind} minQ2 directories: {out.split()}")
    return chosen


def fetch(size_name, local):
    size, name = size_name
    code, out = sh(f"xrdcp -f -N {SERVER}/{name} {local}")
    print(f"xrdcp {name} ({size / 1e6:.1f} MB) -> {local}: exit {code} {out[-300:]}", flush=True)
    return local if code == 0 else None


def describe(tree, pattern=None, limit=400):
    names = [n for n in tree.keys(recursive=True) if pattern is None or re.search(pattern, n)]
    for name in names[:limit]:
        print(f"    {name}: {tree[name].typename}")
    if len(names) > limit:
        print(f"    ... {len(names) - limit} more")


def evgen(path, q):
    import awkward as ak
    import numpy as np
    import uproot

    section(f"EVGEN minQ2={q}: {path}")
    f = uproot.open(path)
    print("keys:", f.keys())
    print("classnames:", f.classnames())
    tree = f["hepmc3_tree"]
    print("entries:", tree.num_entries)
    describe(tree)
    for key in f.keys():
        if "hepmc3_tree" not in key:
            obj = attempt(lambda k=key: f[k])
            print(f"object {key}: {type(obj).__name__}")
            if obj is not None and hasattr(obj, "all_members"):
                print("   members:", {k: (v if not hasattr(v, '__len__') or len(v) < 30 else f'len {len(v)}')
                                      for k, v in obj.all_members.items()})

    n = tree.num_entries
    prefix = "hepmc3_event/"
    def read(name, start, stop):
        candidates = [k for k in tree.keys(recursive=True) if k.endswith(name)]
        return tree[candidates[0]].array(entry_start=start, entry_stop=stop, library="ak")

    section(f"EVGEN minQ2={q}: attributes and cross section")
    for label, start, stop in (("first", 0, 1), ("last", n - 1, n)):
        names = attempt(read, "attribute_name", start, stop)
        strings = attempt(read, "attribute_string", start, stop)
        ids = attempt(read, "attribute_id", start, stop)
        if names is not None:
            for i, name, value in zip(ak.to_list(ids[0]), ak.to_list(names[0]), ak.to_list(strings[0])):
                if i == 0 or name in ("GenCrossSection", "GenPdfInfo"):
                    print(f"  {label} event attribute id={i} {name} = {str(value)[:200]}")
        weights = attempt(read, "weights", start, stop)
        print(f"  {label} event weights: {None if weights is None else ak.to_list(weights[0])[:5]}")
    for key in tree.keys(recursive=True):
        if re.search(r"(?i)cross|xsec|GenRunInfo|weight_names", key):
            print("  branch of interest:", key, attempt(lambda k=key: ak.to_list(tree[k].array(entry_start=n - 1))))

    section(f"EVGEN minQ2={q}: particles")
    stop = min(N_EVGEN, n)
    pid, status = read("particles.pid", 0, stop), read("particles.status", 0, stop)
    comps = {}
    for c in ("m_v1", "m_v2", "m_v3", "m_v4"):
        comps[c] = read(f"particles.momentum.{c}", 0, stop)
    links1, links2 = read("links1", 0, stop), read("links2", 0, stop)
    units = attempt(read, "momentum_unit", 0, 1)
    print("momentum_unit:", None if units is None else ak.to_list(units))
    flat_status = ak.to_numpy(ak.flatten(status))
    print("status histogram:", dict(zip(*[x.tolist() for x in np.unique(flat_status, return_counts=True)])))
    beams = pid[status == 4]
    print("status-4 pids per event (first 5):", ak.to_list(beams[:5]))
    print("status-4 multiplicity histogram:", dict(zip(*[x.tolist() for x in np.unique(ak.to_numpy(ak.num(beams)), return_counts=True)])))
    for event in range(2):
        print(f"  event {event}: first 14 particles (index+1, pid, status, px, py, pz, e)")
        for i in range(min(14, len(pid[event]))):
            print(f"    {i + 1:3d} {pid[event][i]:6d} {status[event][i]:3d} "
                  + " ".join(f"{comps[c][event][i]:11.5f}" for c in comps))
        print("    links (first 30):", list(zip(ak.to_list(links1[event])[:30], ak.to_list(links2[event])[:30])))

    def kinematics(event):
        p, s = ak.to_numpy(pid[event]), ak.to_numpy(status[event])
        v = np.stack([ak.to_numpy(comps[c][event]) for c in comps], axis=1)
        l1, l2 = ak.to_numpy(links1[event]), ak.to_numpy(links2[event])
        ends = {a: b for a, b in zip(l1, l2) if a > 0 and b < 0}       # particle -> end vertex
        outs = {}
        for a, b in zip(l1, l2):
            if a < 0 and b > 0:
                outs.setdefault(a, []).append(b)                       # vertex -> outgoing particles
        beam_e = [i for i in range(len(p)) if s[i] == 4 and p[i] == 11]
        beam_h = [i for i in range(len(p)) if s[i] == 4 and p[i] != 11]
        if not beam_e or not beam_h:
            return None
        def dot(a, b):
            return a[3] * b[3] - a[0] * b[0] - a[1] * b[1] - a[2] * b[2]
        ins = {}
        for a, b in zip(l1, l2):
            if a > 0 and b < 0:
                ins.setdefault(b, []).append(a)                        # vertex -> incoming particles
        current, photons, steps, hard_q2, photon_vertex = beam_e[0] + 1, 0, 0, np.nan, None
        while s[current - 1] != 1 and current in ends and steps < 50:
            vertex = ends[current]
            children = outs.get(vertex, [])
            n_photons = sum(1 for c in children if p[c - 1] == 22)
            photons += n_photons
            if n_photons and photon_vertex is None:
                photon_vertex = ([(int(p[i - 1]), int(s[i - 1])) for i in ins.get(vertex, [])],
                                 [(int(p[c - 1]), int(s[c - 1])) for c in children])
            leptons = [c for c in children if p[c - 1] == 11]
            if not leptons:
                return None
            if s[current - 1] == 21:
                dq = v[current - 1] - v[leptons[0] - 1]
                hard_q2 = -dot(dq, dq)
            current, steps = leptons[0], steps + 1
        k, kp, h = v[beam_e[0]], v[current - 1], v[beam_h[0]]
        qv = k - kp
        q2 = -dot(qv, qv)
        first = [i for i in range(len(p)) if s[i] == 1 and p[i] == 11][0]
        examples.append(photon_vertex)
        return (q2, q2 / (2 * dot(h, qv)), dot(h, qv) / dot(h, k), photons, steps, s[current - 1], dot(k + h, k + h),
                hard_q2, float(first == current - 1))

    examples = []
    results = [kinematics(event) for event in range(stop)]
    good = np.array([r for r in results if r is not None])
    hard, final = good[:, 7], good[:, 0]
    ok = np.isfinite(hard)
    print(f"hard-vertex Q2 (status-21 electron minus its electron child): found in {int(ok.sum())}/{len(good)} events")
    print(f"  min hard Q2/threshold {np.nanmin(hard) / q:.8f}; events with hard Q2 below threshold: {int((hard[ok] < q).sum())}")
    ratio = final[ok] / hard[ok]
    print(f"  final-lepton Q2 / hard Q2: min {ratio.min():.5f} max {ratio.max():.5f}; "
          f"differs by >1e-6: {float((abs(ratio - 1) > 1e-6).mean()):.4f}, >1e-3: {float((abs(ratio - 1) > 1e-3).mean()):.4f}, "
          f">1%: {float((abs(ratio - 1) > 1e-2).mean()):.4f}, >10%: {float((abs(ratio - 1) > 1e-1).mean()):.4f}")
    print(f"  events with final-lepton Q2 below threshold: {int((final < q).sum())}/{len(good)}; "
          f"x > 1: {int((good[:, 1] > 1).sum())}; y > 1 or < 0: {int(((good[:, 2] > 1) | (good[:, 2] < 0)).sum())}")
    print(f"  lineage electron is the first status-1 electron of the record: {float(good[:, 8].mean()):.5f}")
    by_steps = {}
    for row in good:
        by_steps.setdefault(int(row[4]), []).append(abs(row[0] / row[7] - 1) if np.isfinite(row[7]) else np.nan)
    print("  |final/hard - 1| median by number of lepton-line steps:",
          {k: float(np.nanmedian(val)) for k, val in sorted(by_steps.items())})
    shown = [e for e in examples if e is not None][:6]
    for incoming, outgoing in shown:
        print(f"  photon vertex: in {incoming} -> out {outgoing}")
    print(f"lepton-line walk: {len(good)}/{stop} events resolved; steps histogram "
          f"{dict(zip(*[x.tolist() for x in np.unique(good[:, 4], return_counts=True)]))}")
    print(f"  Q2 min {good[:, 0].min():.6f} max {good[:, 0].max():.3f}; min Q2/threshold {good[:, 0].min() / q:.6f}")
    print(f"  x min {good[:, 1].min():.3e} max {good[:, 1].max():.4f}; y min {good[:, 2].min():.4e} max {good[:, 2].max():.4f}")
    print(f"  events with a photon on the lepton line: {int((good[:, 3] > 0).sum())}")
    print(f"  final lepton status values: {np.unique(good[:, 5]).tolist()}; s min/max {good[:, 6].min():.3f}/{good[:, 6].max():.3f}")
    return tree.num_entries


def reco(path, q):
    import awkward as ak
    import numpy as np
    import uproot

    section(f"RECO minQ2={q}: {path}")
    f = uproot.open(path)
    print("keys:", f.keys())
    tree = f["events"]
    n = tree.num_entries
    top = tree.keys(recursive=False)
    print("entries:", n, "top-level branches:", len(top))
    interesting = r"(?i)InclusiveKinematics|ScatteredElectron|Association|^MC|EventHeader|GeneratedParticles|ReconstructedParticles|ReconstructedChargedParticles|HadronicFinalState|Electron"
    print("matching top-level branches:", [name for name in top if re.search(interesting, name)])
    describe(tree, r"^_?InclusiveKinematics(Electron|Truth)|^_?ScatteredElectronsTruth|^_?ReconstructedChargedParticleAssociations|^_?MCScatteredElectron|^_?MCBeamElectrons|^MCParticles[./]|^_MCParticles|^EventHeader")

    section(f"RECO minQ2={q}: metadata")
    for key in f.keys():
        if key.startswith("events"):
            continue
        obj = attempt(lambda k=key: f[k])
        if obj is None or not hasattr(obj, "keys"):
            continue
        print(f"tree {key}: entries {getattr(obj, 'num_entries', '?')}; branches {obj.keys(recursive=False)[:40]}")
    table = {}
    def id_table():
        meta = f["podio_metadata"]
        for name in meta.keys(recursive=True):
            if re.search(r"events___idTable|events___CollectionTypeInfo", name):
                print("   ", name, meta[name].typename)
        ids = names = None
        for name in meta.keys(recursive=True):
            if name.endswith("m_collectionIDs") and "events" in name:
                ids = ak.to_list(meta[name].array()[0])
            if name.endswith("m_names") and "events" in name:
                names = ak.to_list(meta[name].array()[0])
            if name.endswith("collectionID") and "events___CollectionTypeInfo" in name:
                ids = ak.to_list(meta[name].array()[0])
            if name.endswith("._3") or (name.endswith(".name") and "events___CollectionTypeInfo" in name):
                names = ak.to_list(meta[name].array()[0])
        if ids and names:
            table.update(dict(zip(ids, names)))
        print("    collection id table entries:", len(table))
        for name in meta.keys(recursive=False):
            if re.search(r"(?i)version|PodioBuild|EDMDef", name):
                print("   ", name, str(attempt(lambda k=name: ak.to_list(meta[k].array()))[:1])[:300])
    attempt(id_table)
    for key in ("runs", "metadata"):
        if key in f:
            t = f[key]
            for name in t.keys(recursive=True):
                if re.search(r"(?i)GPStringKeys|GPStringValues", name):
                    values = attempt(lambda k=name: ak.to_list(t[k].array()))
                    text = str(values)
                    for match in re.finditer(r"(?i)[^'\"]{0,40}(version|eicrecon|epic|npsim|campaign)[^'\"]{0,60}", text):
                        print("   ", key, name, match.group(0)[:120])

    stop = min(N, n)
    def arr(name):
        return tree[name].array(entry_stop=stop, library="ak")

    section(f"RECO minQ2={q}: inclusive kinematics records")
    for method in ("Electron", "JB", "DA", "Sigma", "ESigma", "Truth", "TruthBare"):
        name = f"InclusiveKinematics{method}"
        if name not in tree:
            print(f"  {name}: ABSENT")
            continue
        q2 = arr(f"{name}/{name}.Q2")
        counts = ak.to_numpy(ak.num(q2))
        print(f"  {name}: records per event {dict(zip(*[x.tolist() for x in np.unique(counts, return_counts=True)]))}"
              f"; fraction with a record {float((counts > 0).mean()):.4f}")
        scat = f"_{name}_scat"
        if scat in tree:
            index = arr(f"{scat}/{scat}.index")
            cid = arr(f"{scat}/{scat}.collectionID")
            unique = np.unique(ak.to_numpy(ak.flatten(cid)))
            print(f"    {scat}: per event {np.unique(ak.to_numpy(ak.num(index))).tolist()}, collection ids "
                  f"{[(int(u), table.get(int(u), table.get(int(u) & 0xFFFFFFFF, '?'))) for u in unique][:6]}, "
                  f"index min/max {int(ak.min(index))}/{int(ak.max(index))}")

    section(f"RECO minQ2={q}: MCParticles and truth")
    pdg, status = arr("MCParticles/MCParticles.PDG"), arr("MCParticles/MCParticles.generatorStatus")
    print("generatorStatus histogram:", dict(zip(*[x.tolist() for x in np.unique(ak.to_numpy(ak.flatten(status)), return_counts=True)])))
    for name in ("MCBeamElectrons", "MCBeamProtons", "MCScatteredElectrons", "MCScatteredProtons", "ScatteredElectronsTruth",
                 "ScatteredElectronsEMinusPz", "MCScatteredElectronAssociations", "ReconstructedChargedParticleAssociations",
                 "ReconstructedParticleAssociations", "MCParticlesHeadOnFrameNoBeamFX", "GeneratedParticles"):
        present = name in tree
        extra = ""
        if present:
            subs = [k for k in tree[name].keys() if not k.endswith("_begin") and not k.endswith("_end")]
            first = attempt(lambda s=subs: ak.to_numpy(ak.num(tree[s[0]].array(entry_stop=stop))))
            if first is not None:
                extra = f" per event {dict(zip(*[x.tolist() for x in np.unique(first, return_counts=True)]))}" if len(np.unique(first)) < 8 else f" per event mean {first.mean():.2f}"
            extra += f"; fields {[s.split('.')[-1] for s in subs][:12]}"
        print(f"  {name}: {'present' if present else 'ABSENT'}{extra}")
        for rel in (f"_{name}_rec", f"_{name}_sim"):
            if rel in tree:
                cid = np.unique(ak.to_numpy(ak.flatten(arr(f"{rel}/{rel}.collectionID"))))
                print(f"    {rel}: collection ids {[(int(u), table.get(int(u), '?')) for u in cid][:4]}")
    px, py, pz = (arr(f"MCParticles/MCParticles.momentum.{c}") for c in "xyz")
    mass = arr("MCParticles/MCParticles.mass")
    par_b, par_e = arr("MCParticles/MCParticles.parents_begin"), arr("MCParticles/MCParticles.parents_end")
    par_index = arr("_MCParticles_parents/_MCParticles_parents.index")
    for event in range(2):
        print(f"  event {event}: first 10 MCParticles (i, PDG, status, px, py, pz, mass, parents)")
        for i in range(min(10, len(pdg[event]))):
            parents = ak.to_list(par_index[event][par_b[event][i]:par_e[event][i]])
            print(f"    {i:3d} {pdg[event][i]:6d} {status[event][i]:3d} {px[event][i]:10.4f} {py[event][i]:10.4f} "
                  f"{pz[event][i]:10.4f} {mass[event][i]:9.5f} {parents}")

    def truth(event):
        p, s = ak.to_numpy(pdg[event]), ak.to_numpy(status[event])
        m = ak.to_numpy(mass[event])
        v = np.stack([ak.to_numpy(a[event]) for a in (px, py, pz)], axis=1)
        e = np.sqrt((v ** 2).sum(axis=1) + m ** 2)
        be = [i for i in range(len(p)) if s[i] == 4 and p[i] == 11]
        bh = [i for i in range(len(p)) if s[i] == 4 and p[i] != 11]
        fe = [i for i in range(len(p)) if s[i] == 1 and p[i] == 11]
        if not be or not bh or not fe:
            return None
        def four(i):
            return np.array([v[i][0], v[i][1], v[i][2], e[i]])
        def dot(a, b):
            return a[3] * b[3] - a[0] * b[0] - a[1] * b[1] - a[2] * b[2]
        k, kp, h = four(be[0]), four(fe[0]), four(bh[0])
        qv = k - kp
        return -dot(qv, qv), -dot(qv, qv) / (2 * dot(h, qv)), fe[0]
    mine = [truth(event) for event in range(stop)]
    for name in ("InclusiveKinematicsTruth", "InclusiveKinematicsTruthBare"):
        if name not in tree:
            continue
        q2, x = arr(f"{name}/{name}.Q2"), arr(f"{name}/{name}.x")
        ratios_q, ratios_x = [], []
        for event in range(stop):
            if mine[event] is not None and len(q2[event]) > 0:
                ratios_q.append(q2[event][0] / mine[event][0])
                ratios_x.append(x[event][0] / mine[event][1])
        rq, rx = np.array(ratios_q), np.array(ratios_x)
        print(f"  {name}.Q2 / (first status-1 electron Q2): n={len(rq)} median {np.median(rq):.6f} "
              f"within 1e-3: {float((abs(rq - 1) < 1e-3).mean()):.4f}; x ratio within 1e-3: {float((abs(rx - 1) < 1e-3).mean()):.4f}")
    resolved = np.array([m[0] for m in mine if m is not None])
    print(f"  first-status-1-electron Q2: resolved {len(resolved)}/{stop}; min {resolved.min():.5f} min/threshold {resolved.min() / q:.5f}")
    print(f"  index of first status-1 electron histogram: {dict(zip(*[x.tolist() for x in np.unique([m[2] for m in mine if m is not None], return_counts=True)]))}")

    section(f"RECO minQ2={q}: is the candidate the true scattered electron")
    def candidate():
        scat = "_InclusiveKinematicsElectron_scat"
        index = arr(f"{scat}/{scat}.index")
        for assoc in ("ReconstructedChargedParticleAssociations", "ReconstructedParticleAssociations"):
            if assoc not in tree:
                continue
            rec = arr(f"_{assoc}_rec/_{assoc}_rec.index")
            sim = arr(f"_{assoc}_sim/_{assoc}_sim.index")
            total = matched = linked = 0
            for event in range(stop):
                if len(index[event]) == 0 or mine[event] is None:
                    continue
                total += 1
                sims = [int(s) for r, s in zip(rec[event], sim[event]) if r == index[event][0]]
                linked += bool(sims)
                matched += mine[event][2] in sims
            print(f"  via {assoc}: selected {total}, candidate has an association {linked}, linked to first status-1 electron {matched}")
    attempt(candidate)
    return n


def rucio(q):
    """Find one replica of the RECO dataset through Rucio and return a local copy, or None."""
    section(f"Rucio: RECO minQ2={q}")
    did = f"epic:/{RECO.format(q=q)}"
    for command in (
        "env | grep -i -E 'rucio|x509|bearer|token' | cut -c1-200",
        "ls -la /opt/local/etc/rucio* /opt/rucio/etc /etc/rucio* 2>&1 | head -20",
        "for f in /opt/local/etc/rucio/rucio.cfg /opt/local/etc/rucio.cfg /opt/rucio/etc/rucio.cfg /etc/rucio.cfg; "
        "do [ -f $f ] && echo \"== $f\" && grep -v -i -E 'password|secret' $f; done",
        "timeout 60 rucio whoami 2>&1 | tail -15",
        f"timeout 120 rucio list-dids --filter type=all '{did}' 2>&1 | tail -8",
        f"timeout 120 rucio list-dataset-replicas '{did}' 2>&1 | tail -12",
    ):
        print(f"$ {command}\n{sh(command)[1][-3000:]}", flush=True)
    urls = []
    for command in (
        f"timeout 300 rucio list-file-replicas --protocols root --pfns '{did}' 2>&1",
        f"timeout 300 rucio replica list file --protocols root --pfns '{did}' 2>&1",
    ):
        code, out = sh(command)
        found = re.findall(r"root://[^\s|]+", out)
        print(f"$ {command}\nexit {code}, {len(found)} root:// replicas; output tail: {out[-600:]}", flush=True)
        if found:
            urls = found
            break
    hosts = sorted({re.match(r"root://[^/]+", u).group(0) for u in urls})
    print("replica hosts:", hosts, "; replicas:", len(urls), "; unique files:", len({u.rsplit('/', 1)[-1] for u in urls}))
    for u in sorted(urls)[:3]:
        print("   ", u)
    for url in sorted(urls, key=lambda u: ("bnl" not in u.lower(), u))[:6]:
        local = f"/tmp/reco_{q}.root"
        code, out = sh(f"timeout 600 xrdcp -f -N '{url}' {local}")
        print(f"xrdcp {url}: exit {code} {out[-300:]}", flush=True)
        if code == 0:
            print(sh(f"ls -l {local}")[1])
            return local
    return None


def main():
    attempt(versions)
    counts = {}
    for q in (1, 1000):
        local = attempt(rucio, q)
        if local:
            counts[("reco", q)] = attempt(reco, local, q)
            sh(f"rm -f {local}")
    section("event counts of the probed files")
    print(counts)
    return
    chosen = attempt(directories) or {}
    for q in (1, 1000):
        for kind, function in (("evgen", evgen), ("reco", reco)):
            if (kind, q) not in chosen:
                print(f"no file chosen for {kind} minQ2={q}")
                continue
            local = fetch(chosen[(kind, q)], f"/tmp/{kind}_{q}.root")
            if local:
                counts[(kind, q)] = attempt(function, local, q)
                sh(f"rm -f {local}")
    section("event counts of the probed files")
    print(counts)


if __name__ == "__main__":
    main()
