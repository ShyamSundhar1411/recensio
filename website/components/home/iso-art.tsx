/**
 * Isometric line drawings for the "Under the hood" cards, as plain SVG. Colours come from CSS
 * variables (light and dark), and the small motions are CSS animations that reduced motion turns off.
 */

const C = Math.cos(Math.PI / 6);

type P = [number, number];
const iso = (x: number, y: number, z: number, o: P = [180, 140]): P => [o[0] + (x - y) * C, o[1] + (x + y) * 0.5 - z];
const pts = (list: P[]) => list.map(([a, b]) => `${a.toFixed(1)},${b.toFixed(1)}`).join(' ');

type Tone = 'base' | 'plate' | 'accent' | 'soft';

function Box({
  x,
  y,
  z,
  w,
  d,
  h,
  tone = 'base',
  className,
}: {
  x: number;
  y: number;
  z: number;
  w: number;
  d: number;
  h: number;
  tone?: Tone;
  className?: string;
}) {
  const top = [iso(x, y, z + h), iso(x + w, y, z + h), iso(x + w, y + d, z + h), iso(x, y + d, z + h)];
  const left = [iso(x, y + d, z), iso(x + w, y + d, z), iso(x + w, y + d, z + h), iso(x, y + d, z + h)];
  const right = [iso(x + w, y, z), iso(x + w, y + d, z), iso(x + w, y + d, z + h), iso(x + w, y, z + h)];
  return (
    <g className={`iso-${tone} ${className ?? ''}`}>
      <polygon points={pts(left)} className="f-left" />
      <polygon points={pts(right)} className="f-right" />
      <polygon points={pts(top)} className="f-top" />
    </g>
  );
}

/** a strip on the top face of a box, between y0 and y1 */
function Strip({ x, y0, y1, z, w, className }: { x: number; y0: number; y1: number; z: number; w: number; className?: string }) {
  return <polygon className={className} points={pts([iso(x, y0, z), iso(x + w, y0, z), iso(x + w, y1, z), iso(x, y1, z)])} />;
}

function Plate() {
  return (
    <g>
      <Box x={-92} y={-92} z={0} w={184} d={184} h={7} tone="plate" />
      <Box x={-88} y={-88} z={9} w={176} d={176} h={7} tone="plate" />
      <Box x={-84} y={-84} z={18} w={168} d={168} h={6} tone="plate" />
    </g>
  );
}

function Frame({ children, label }: { children: React.ReactNode; label: string }) {
  return (
    <svg viewBox="0 -8 360 258" className="rc-iso h-auto w-full" role="img" aria-label={label}>
      {children}
    </svg>
  );
}

/** The version ledger: a stack of version layers, each with the one segment it changed lit. */
export function LedgerArt() {
  const layers = [
    { z: 32, lit: 0 },
    { z: 47, lit: 2 },
    { z: 62, lit: 1 },
    { z: 77, lit: 3 },
  ];
  return (
    <Frame label="A stack of version layers on a base plate; each layer lights only the segment it changed.">
      <Plate />
      {/* the trunk the layers hang on */}
      <Box x={-62} y={-62} z={24} w={10} d={10} h={66} tone="soft" />
      {layers.map((layer, i) => (
        <g key={i} className="iso-float" style={{ animationDelay: `${i * -0.7}s` }}>
          <Box x={-58} y={-46} z={layer.z} w={116} d={92} h={6} />
          {[0, 1, 2, 3].map((s) => (
            <Strip
              key={s}
              x={-50}
              y0={-38 + s * 20}
              y1={-26 + s * 20}
              z={layer.z + 6}
              w={100}
              className={s === layer.lit ? 'iso-lit' : 'iso-seg'}
            />
          ))}
        </g>
      ))}
      <g className="iso-pin">
        <line {...lineProps(iso(70, 30, 24), iso(70, 30, 118))} className="iso-stroke" />
        <circle cx={iso(70, 30, 118)[0]} cy={iso(70, 30, 118)[1]} r={4} className="iso-node-acc" />
      </g>
    </Frame>
  );
}

const lineProps = ([x1, y1]: P, [x2, y2]: P) => ({ x1, y1, x2, y2 });

/** Change sets flowing from the ledger to a vector index and a graph index. */
export function FlowArt() {
  const z = 24;
  const from = iso(-38, -20, z);
  const toVec = iso(28, -46, z);
  const toGraph = iso(28, 34, z);
  const mid1 = iso(-4, -20, z);
  const mid2 = iso(-4, 34, z);
  const pathA = `M${from[0]},${from[1]} L${mid1[0]},${mid1[1]} L${iso(-4, -46, z)[0]},${iso(-4, -46, z)[1]} L${toVec[0]},${toVec[1]}`;
  const pathB = `M${from[0]},${from[1]} L${mid1[0]},${mid1[1]} L${mid2[0]},${mid2[1]} L${toGraph[0]},${toGraph[1]}`;
  const gx = (x: number, y: number) => iso(x, y, z + 26);
  return (
    <Frame label="A ledger block sends change sets along two paths, to a vector index and a graph index.">
      <Plate />
      <path d={pathA} className="iso-path" />
      <path d={pathB} className="iso-path" />
      <path d={pathA} className="iso-flow" />
      <path d={pathB} className="iso-flow" style={{ animationDelay: '-1.1s' }} />
      {/* the ledger */}
      <Box x={-74} y={-40} z={z} w={36} d={40} h={52} />
      {[0, 1, 2, 3].map((i) => (
        <line
          key={i}
          {...lineProps(iso(-74 + 6, 0, z + 11 + i * 11), iso(-74 + 30, 0, z + 11 + i * 11))}
          className={i === 2 ? 'iso-stroke-acc' : 'iso-stroke'}
        />
      ))}
      {/* vector index */}
      <Box x={28} y={-72} z={z} w={50} d={50} h={26} />
      {[0, 1, 2, 3].flatMap((i) =>
        [0, 1, 2, 3].map((j) => {
          const [cx, cy] = gx(34 + i * 12, -66 + j * 12);
          return <circle key={`${i}${j}`} cx={cx} cy={cy} r={1.6} className={(i + j) % 5 === 1 ? 'iso-node-acc iso-blink' : 'iso-dot'} style={{ animationDelay: `${(i * 4 + j) * -0.31}s` }} />;
        }),
      )}
      {/* graph index */}
      <Box x={28} y={10} z={z} w={50} d={50} h={26} />
      {(() => {
        const n = [gx(40, 20), gx(66, 24), gx(50, 44), gx(70, 52), gx(36, 52)];
        const e = [
          [0, 1],
          [0, 2],
          [1, 3],
          [2, 3],
          [2, 4],
        ];
        return (
          <g>
            {e.map(([a, b], i) => (
              <line key={i} {...lineProps(n[a], n[b])} className="iso-stroke" />
            ))}
            {n.map(([cx, cy], i) => (
              <circle key={i} cx={cx} cy={cy} r={2.6} className={i === 2 ? 'iso-node-acc' : 'iso-node'} />
            ))}
          </g>
        );
      })()}
      {/* packets */}
      <circle r={3} className="iso-packet">
        <animateMotion dur="2.8s" repeatCount="indefinite" path={pathA} />
      </circle>
      <circle r={3} className="iso-packet">
        <animateMotion dur="2.8s" begin="-1.4s" repeatCount="indefinite" path={pathB} />
      </circle>
    </Frame>
  );
}

/** An agent calling the ledger's MCP tools. */
export function AgentArt() {
  const tools = ['search(as_of)', 'what_changed', 'impact', 'attest'];
  // a standing panel in the plane y = -40, facing the viewer's left
  const o = iso(-40, -30, 96);
  const z = 24;
  const agent = iso(46, 40, z + 22);
  const port = iso(46, -30, z + 34);
  return (
    <Frame label="An agent connected to a panel of MCP tools: search as of, what changed, impact and attest.">
      <Plate />
      <Box x={-46} y={-46} z={z} w={100} d={16} h={8} tone="soft" />
      <g transform={`matrix(${C} 0.5 0 1 ${o[0]} ${o[1]})`}>
        <rect x={0} y={0} width={92} height={64} rx={4} className="iso-panel" />
        <rect x={0} y={0} width={92} height={13} rx={4} className="iso-panel-head" />
        <text x={6} y={9.4} className="iso-label">
          MCP
        </text>
        {tools.map((tool, i) => (
          <g key={tool}>
            <rect x={5} y={16.5 + i * 11.5} width={82} height={10} rx={2.5} className="iso-row" style={{ animationDelay: `${i * 1.1}s` }} />
            <text x={9} y={24 + i * 11.5} className="iso-text">
              {tool}
            </text>
          </g>
        ))}
      </g>
      <path d={`M${agent[0]},${agent[1]} C${agent[0] - 10},${agent[1] - 40} ${port[0] + 30},${port[1] + 10} ${port[0]},${port[1]}`} className="iso-path" />
      <path d={`M${agent[0]},${agent[1]} C${agent[0] - 10},${agent[1] - 40} ${port[0] + 30},${port[1] + 10} ${port[0]},${port[1]}`} className="iso-flow" />
      {/* the agent */}
      <Box x={30} y={26} z={z} w={30} d={30} h={20} tone="accent" />
      <circle cx={agent[0]} cy={agent[1]} r={4.5} className="iso-node-acc" />
      <circle cx={agent[0]} cy={agent[1]} r={4.5} className="iso-ping" />
    </Frame>
  );
}
