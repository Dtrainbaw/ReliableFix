"""Stable lexical ordering of the already authorized and clipped keyword hits."""
import re


def terms(text):
    words = re.findall(r"[A-Za-z][A-Za-z_0-9]*", text)
    result = {word.lower() for word in words}
    for word in words:
        result.update(re.sub(r"([a-z])([A-Z])", r"\1_\2", word).lower().split("_"))
    return {w for w in result if len(w)>2 and w not in
            {"the","and","for","with","that","are","when","should","from","they","this"}}


def order_hits(issue, hits, ranked):
    vocabulary = terms(issue)
    evidence = []
    for pos, hit in enumerate(hits):
        path, _, line = hit.split(":",2)
        file_terms = sorted(terms(path.removesuffix(".py")) & vocabulary)
        line_terms = sorted(terms(line) & vocabulary)
        definition = re.match(r"\s*(?:async\s+)?(?:class|def)\s+(\w+)", line)
        named = bool(definition and definition[1].lower() in vocabulary)
        filename = path.rsplit("/",1)[-1]
        explicit_file = bool(re.search(r"(?<![\w.])"+re.escape(filename)+r"(?![\w.])",issue,re.I))
        score = 8*explicit_file + 4*named + 2*len(file_terms) + len(line_terms)
        evidence.append(dict(index=pos,score=score,explicit_file=explicit_file,named=named,
                             file_terms=file_terms,line_terms=line_terms))
    if ranked:
        evidence.sort(key=lambda row:-row["score"])
    return evidence
