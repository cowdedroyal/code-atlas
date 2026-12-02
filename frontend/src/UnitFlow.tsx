import type React from "react";
import { Fragment, useEffect, useRef, useState } from "react";
import type { CodeUnitEvidence, GlossaryTerm, IoBox, IoRow } from "./types";
import { t } from "./i18n";

// One step of an explainer, drawn as B = f(A): input boxes → call + steps → output boxes, source last.

const boxes = (io: CodeUnitEvidence["in"]): IoBox[] | string | undefined =>
  typeof io === "string" ? (io.trim() ? io : undefined) : io?.length ? io : undefined;

// Values only break after `(`, `[` or `,`, so a name is never split in half.
function fmt(s: string): React.ReactNode {
  return s.split(/(?<=[([,])/).map((part, i) => <Fragment key={i}>{i > 0 && <wbr />}{part}</Fragment>);
}

function termFor(glossary: Map<string, GlossaryTerm>, k: string): GlossaryTerm | undefined {
  return glossary.get(k) ?? glossary.get(k.replace(/^_+/, ""));
}

function Row({
  row, lit, dim, extra, glossary, onOpen,
}: {
  row: IoRow;
  lit: boolean;
  dim: boolean;
  extra?: boolean;
  glossary: Map<string, GlossaryTerm>;
  onOpen: (target: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [tip, setTip] = useState(false);
  const term = termFor(glossary, row.k);
  return (
    <div className={`uf-row${row.mark ? " mark" : ""}${lit ? " lit" : ""}${dim ? " dim" : ""}${extra ? " extra" : ""}`}>
      {term
        ? <button type="button" className="uf-k link" onClick={() => setTip((x) => !x)}>{row.k}</button>
        : <span className="uf-k">{row.k}</span>}
      <div className="uf-v">
        {row.sub?.length
          ? <button type="button" className={`uf-exp${open ? " open" : ""}`} onClick={() => setOpen((x) => !x)}>
              <span>{fmt(row.v)}</span>
              <span className="uf-exp-pill">
                <span className="uf-caret">▸</span>
                <span>{row.n ?? row.sub.length} {t("unitItems")}</span>
              </span>
            </button>
          : <span className={row.schema ? "uf-schema-v" : undefined}>{fmt(row.v)}</span>}
        {open && row.sub && (
          <div className="uf-sub">
            {row.sub.map(([k, v]) => (
              <div key={k} className="uf-sub-row">
                <span className="uf-sk">{k}</span>
                <span>{fmt(v)}</span>
              </div>
            ))}
          </div>
        )}
      </div>
      {tip && term && (
        <div className="uf-tip">
          <div>{term.what}</div>
          {term.example && <span className="uf-tip-ex">{term.example}</span>}
          {term.target && (
            <button type="button" className="uf-tip-jump" onClick={() => onOpen(term.target!)}>
              {t("termJump")} · {term.target.split("/").slice(-2).join("/")}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

// One key column per box, as wide as its longest name but never more than about a third of the panel.
const keyWidth = (box: IoBox, showAll: boolean) => {
  const rows = showAll && box.more?.length ? [...box.rows, ...box.more] : box.rows;
  return Math.min(20, Math.max(6, ...rows.map((r) => r.k.length)));
};

function Box({
  box, litKeys, glossary, onOpen, resolveTypeTarget,
}: {
  box: IoBox | string;
  litKeys: Set<string> | null;
  glossary: Map<string, GlossaryTerm>;
  onOpen: (target: string) => void;
  resolveTypeTarget?: (typeName: string) => string | undefined;
}) {
  const [showAll, setShowAll] = useState(false);
  if (typeof box === "string") return <section className="uf-box"><div className="uf-raw">{fmt(box)}</div></section>;
  const typeTarget = box.type ? (box.type_target || resolveTypeTarget?.(box.type)) : undefined;
  const extraCount = box.more?.length ?? 0;
  return (
    <section className="uf-box" style={{ "--uf-kw": `${keyWidth(box, showAll)}ch` } as React.CSSProperties}>
      <header className="uf-box-h">
        <span className="uf-var">{box.var}</span>
        {box.type && (
          typeTarget
            ? <button type="button" className="uf-type link" onClick={() => onOpen(typeTarget)} title={t("unitOpenTypeHint")}>
                : {box.type} ↗
              </button>
            : <span className="uf-type">: {box.type}</span>
        )}
        {extraCount > 0 && (
          <button type="button" className={`uf-more-btn${showAll ? " on" : ""}`}
                  onClick={() => setShowAll((x) => !x)} aria-expanded={showAll}>
            <span className="uf-caret">▸</span>
            <span>{showAll ? t("unitHideAllFields") : `${t("unitShowAllFields")} (+${extraCount})`}</span>
          </button>
        )}
      </header>
      <div className="uf-rows">
        {box.rows.map((r) => (
          <Row key={r.k} row={r} glossary={glossary} onOpen={onOpen}
               lit={Boolean(litKeys?.has(r.k))} dim={Boolean(litKeys && !litKeys.has(r.k))} />
        ))}
        {showAll && box.more && box.more.length > 0 && (
          <>
            <div className="uf-more-sep">{t("unitOtherFields")}</div>
            {box.more.map((r) => (
              <Row key={`more:${r.k}`} row={r} glossary={glossary} onOpen={onOpen} extra
                   lit={Boolean(litKeys?.has(r.k))} dim={Boolean(litKeys && !litKeys.has(r.k))} />
            ))}
          </>
        )}
      </div>
    </section>
  );
}

export function UnitFlow({
  units, glossary, locOf, nameOf, onOpen, onOpenFile, resolveTypeTarget, renderSource,
}: {
  units: CodeUnitEvidence[];
  glossary: Map<string, GlossaryTerm>;
  locOf: (target: string, line?: number) => string;
  nameOf: (target: string) => string;
  onOpen: (target: string) => void;
  onOpenFile?: (target: string) => void;
  resolveTypeTarget?: (typeName: string) => string | undefined;
  renderSource: (target: string, focus?: [number, number]) => React.ReactNode;
}) {
  const [active, setActive] = useState<{ unit: number; step: number } | null>(null);
  const [openSrc, setOpenSrc] = useState<Set<number>>(new Set());
  const sourceRef = useRef<HTMLElement>(null);
  const unitsKey = units.map((u) => u.target).join("|");
  useEffect(() => { setActive(null); setOpenSrc(new Set()); }, [unitsKey]);

  const pick = (unit: number, step: number) => {
    const same = active?.unit === unit && active.step === step;
    setActive(same ? null : { unit, step });
    if (!same) {
      setOpenSrc((prev) => new Set([...prev, unit]));
      requestAnimationFrame(() => sourceRef.current?.scrollIntoView({ block: "nearest", behavior: "smooth" }));
    }
  };
  const activeStep = active ? units[active.unit]?.steps?.[active.step] : undefined;
  const ins = units.map((u) => boxes(u.in));
  const outs = units.map((u) => boxes(u.out));
  // The next unit continues from this output when its only input is a variable this unit produced.
  const chained = units.map((_, i) => {
    const prev = outs[i - 1], cur = ins[i];
    return i > 0 && Array.isArray(prev) && Array.isArray(cur) && cur.length === 1 && prev.some((b) => b.var === cur[0].var);
  });
  const litFor = (unit: number, side: "in" | "out"): Set<string> | null => {
    if (!active || !activeStep) return null;
    if (active.unit === unit) return new Set((side === "in" ? activeStep.reads : activeStep.writes) ?? []);
    if (side === "out" && active.unit === unit + 1 && chained[unit + 1]) return new Set(activeStep.reads ?? []);
    return null;
  };

  return (
    <div className="uflow">
      {units.map((u, i) => {
        const inB = ins[i], outB = outs[i];
        const hasFlow = Boolean(u.call || inB || outB || u.steps?.length);
        return (
          <div key={`${u.target}:${i}`} className="uf-unit">
            {i > 0 && !chained[i] && <div className="uf-gap" />}
            {!chained[i] && (Array.isArray(inB)
              ? inB.map((b) => <Box key={b.var} box={b} litKeys={litFor(i, "in")} glossary={glossary} onOpen={onOpen} resolveTypeTarget={resolveTypeTarget} />)
              : inB && <Box box={inB} litKeys={null} glossary={glossary} onOpen={onOpen} />)}
            <div className={`uf-edge${hasFlow && outB ? "" : " bare"}`}>
              <div className="uf-rail" />
              <div className="uf-edge-body">
                <div className="uf-call">
                  <code>{u.call || nameOf(u.target)}</code>
                  <button type="button" className="uf-loc" onClick={() => onOpen(u.target)} title={t("unitOpenSymbolHint")}>
                    {locOf(u.target)} ↗
                  </button>
                </div>
                {(u.gist || u.role) && <p className="uf-gist">{u.gist || u.role}</p>}
                {u.steps?.length ? (
                  <ol className="uf-steps">
                    {u.steps.map((s, j) => (
                      <li key={j}>
                        <button type="button" className={active?.unit === i && active.step === j ? "on" : ""} onClick={() => pick(i, j)}>
                          <span className="uf-n">{j + 1}</span>
                          <span>{s.text}</span>
                          {s.lines && <span className="uf-lines">{s.lines[0] === s.lines[1] ? s.lines[0] : `${s.lines[0]}–${s.lines[1]}`}</span>}
                        </button>
                      </li>
                    ))}
                  </ol>
                ) : null}
              </div>
            </div>
            {Array.isArray(outB)
              ? outB.map((b) => <Box key={b.var} box={b} litKeys={litFor(i, "out")} glossary={glossary} onOpen={onOpen} resolveTypeTarget={resolveTypeTarget} />)
              : outB && <Box box={outB} litKeys={null} glossary={glossary} onOpen={onOpen} />}
          </div>
        );
      })}
      <section className="uf-source" ref={sourceRef}>
        {units.map((u, i) => {
          const open = openSrc.has(i);
          const step = active?.unit === i ? activeStep : undefined;
          const target = step?.target ?? u.target;
          return (
            <div key={`${u.target}:${i}`} className={`uf-src${open ? " open" : ""}`}>
              <div className="uf-src-head">
                <button type="button" className="uf-src-toggle"
                        onClick={() => setOpenSrc((prev) => { const n = new Set(prev); if (n.has(i)) n.delete(i); else n.add(i); return n; })}>
                  <span className="uf-caret">▸</span>
                  <span>{t("unitSource")}</span>
                  <span className="uf-src-name">{nameOf(target)}</span>
                </button>
                <div className="uf-src-actions">
                  <button type="button" className="uf-loc" onClick={() => onOpen(target)} title={t("unitOpenSymbolHint")}>
                    {locOf(target, step?.lines?.[0])} ↗
                  </button>
                  {onOpenFile && (
                    <button type="button" className="uf-open-full" onClick={() => onOpenFile(target)} title={t("unitOpenSymbolHint")}>
                      {t("unitOpenFull")}
                    </button>
                  )}
                </div>
              </div>
              {open && <div className="uf-src-body">{renderSource(target, step?.lines ?? u.focus_line)}</div>}
            </div>
          );
        })}
      </section>
    </div>
  );
}
