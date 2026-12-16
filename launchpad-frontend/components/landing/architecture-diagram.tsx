type Box = { title: string; sub?: string[] };

const LAUNCHPAD: Box[] = [
  { title: 'Control plane', sub: ['dashboard, API, workers'] },
  { title: 'Launchpad database', sub: ['account id, region, app config,', 'deploy history, member emails,', 'encrypted env vars, GitHub token'] },
  { title: 'OIDC issuer', sub: ['signs 5-minute tokens; public keys', 'at /.well-known/jwks.json'] },
];

const ROLE: Box = { title: 'LaunchpadDeploymentRole', sub: ['trusts Launchpad’s OIDC issuer + your infrastructure id'] };

const YOURS: Box[] = [
  { title: 'CodeBuild', sub: ['builds your images'] },
  { title: 'ECR', sub: ['your images'] },
  { title: 'CloudFront', sub: ['HTTPS app URL, domains'] },
  { title: 'Network', sub: ['VPC, NAT gateway, ALB'] },
  { title: 'ECS Fargate', sub: ['your running services'] },
  { title: 'Databases', sub: ['RDS · Redis · DocumentDB'] },
  { title: 'CloudWatch Logs', sub: ['app and build logs'] },
  { title: 'Terraform state', sub: ['S3 + DynamoDB lock'] },
];

const BOX = 'fill-card stroke-border';
const TITLE = 'fill-foreground text-[12px] font-medium';
const SUB = 'fill-muted-foreground text-[11px]';
const LABEL = 'fill-muted-foreground font-mono text-[11px] tracking-wide';

function SvgBox({ x, y, w, h, box, accent }: { x: number; y: number; w: number; h: number; box: Box; accent?: boolean }) {
  return (
    <g>
      <rect x={x} y={y} width={w} height={h} rx={6} className={accent ? 'fill-brand-soft stroke-brand' : BOX} strokeWidth={1} />
      <text x={x + 12} y={y + 20} className={TITLE}>{box.title}</text>
      {box.sub?.map((line, i) => (
        <text key={line} x={x + 12} y={y + 36 + i * 14} className={SUB}>{line}</text>
      ))}
    </g>
  );
}

function boxHeight(b: Box) {
  return 30 + (b.sub?.length ?? 0) * 14;
}

function stack(boxes: Box[], top: number, gap: number) {
  const nodes: { b: Box; y: number; h: number }[] = [];
  let y = top;
  for (const b of boxes) {
    const h = boxHeight(b);
    nodes.push({ b, y, h });
    y += h + gap;
  }
  return { nodes, end: y };
}

const WIDE_LEFT = stack(LAUNCHPAD, 76, 14).nodes;
const NARROW_LEFT = stack(LAUNCHPAD, 52, 10);

function Markers({ id }: { id: string }) {
  return (
    <defs>
      <marker id={`${id}-arrow`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
        <path d="M0 0 L10 5 L0 10 z" className="fill-brand" />
      </marker>
      <marker id={`${id}-arrow-muted`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
        <path d="M0 0 L10 5 L0 10 z" className="fill-muted-foreground" />
      </marker>
    </defs>
  );
}

function Wide() {
  const left = WIDE_LEFT;
  return (
    <svg viewBox="0 0 960 470" className="hidden h-auto w-full md:block" role="img" aria-labelledby="arch-wide-title">
      <title id="arch-wide-title">Architecture: Launchpad’s dashboard and API, and your AWS account, joined only by LaunchpadDeploymentRole</title>
      <Markers id="wide" />
      <text x={16} y={30} className={LABEL}>LAUNCHPAD</text>
      <rect x={16} y={44} width={316} height={380} rx={10} className="fill-surface-1 stroke-border" />
      {left.map(({ b, y: by, h }) => (
        <SvgBox key={b.title} x={32} y={by} w={284} h={h} box={b} />
      ))}

      <line x1={376} y1={20} x2={376} y2={436} className="stroke-muted-foreground" strokeDasharray="4 5" />
      <line x1={376} y1={20} x2={376} y2={436} className="arch-overlay arch-boundary stroke-brand" strokeWidth={2} strokeDasharray="4 5" />
      <text x={376} y={458} textAnchor="middle" className={LABEL}>TRUST BOUNDARY</text>

      <text x={420} y={30} className={LABEL}>YOUR AWS ACCOUNT</text>
      <rect x={420} y={44} width={524} height={380} rx={10} className="fill-surface-1 stroke-border" />
      <SvgBox x={436} y={64} w={492} h={boxHeight(ROLE)} box={ROLE} accent />
      {YOURS.map((b, i) => (
        <SvgBox key={b.title} x={436 + (i % 2) * 252} y={130 + Math.floor(i / 2) * 64} w={240} h={52} box={b} />
      ))}
      <text x={436} y={410} className={SUB}>Everything in this account is created by Terraform through the role.</text>

      <line x1={316} y1={96} x2={434} y2={96} className="arch-overlay arch-pulse stroke-brand" strokeWidth={8} strokeLinecap="round" />
      <line x1={316} y1={96} x2={434} y2={96} className="arch-draw-x stroke-brand" strokeWidth={1.75} markerEnd="url(#wide-arrow)" />
      <g className="arch-label">
        <rect x={326} y={66} width={100} height={18} rx={3} className="fill-background" />
        <text x={376} y={79} textAnchor="middle" className="fill-brand font-mono text-[11px]">signed token</text>
        <rect x={326} y={106} width={100} height={18} rx={3} className="fill-background" />
        <text x={376} y={119} textAnchor="middle" className="fill-brand font-mono text-[11px]">infra:&lt;id&gt;</text>
      </g>

    </svg>
  );
}

function Narrow() {
  const left = NARROW_LEFT.nodes;
  const panelEnd = NARROW_LEFT.end + 6;
  const boundary = panelEnd + 34;
  const accountTop = boundary + 46;
  const roleY = accountTop + 16;
  const gridY = roleY + boxHeight(ROLE) + 14;
  const rows = Math.ceil(YOURS.length / 2);
  const accountEnd = gridY + rows * 58 + 30;

  return (
    <svg viewBox={`0 0 360 ${accountEnd + 8}`} className="h-auto w-full md:hidden" role="img" aria-labelledby="arch-narrow-title">
      <title id="arch-narrow-title">Architecture: Launchpad’s dashboard and API, and your AWS account, joined only by LaunchpadDeploymentRole</title>
      <Markers id="narrow" />
      <text x={8} y={28} className={LABEL}>LAUNCHPAD</text>
      <rect x={8} y={38} width={328} height={panelEnd - 38} rx={10} className="fill-surface-1 stroke-border" />
      {left.map(({ b, y: by, h }) => (
        <SvgBox key={b.title} x={20} y={by} w={304} h={h} box={b} />
      ))}

      <line x1={0} y1={boundary} x2={360} y2={boundary} className="stroke-muted-foreground" strokeDasharray="4 5" />
      <line x1={0} y1={boundary} x2={360} y2={boundary} className="arch-overlay arch-boundary stroke-brand" strokeWidth={2} strokeDasharray="4 5" />
      <text x={352} y={boundary - 6} textAnchor="end" className={LABEL}>TRUST BOUNDARY</text>

      <line x1={90} y1={panelEnd} x2={90} y2={roleY - 2} className="arch-overlay arch-pulse stroke-brand" strokeWidth={8} strokeLinecap="round" />
      <line x1={90} y1={panelEnd} x2={90} y2={roleY - 2} className="arch-draw-y stroke-brand" strokeWidth={1.75} markerEnd="url(#narrow-arrow)" />
      <g className="arch-label">
        <rect x={98} y={boundary + 6} width={170} height={18} rx={3} className="fill-background" />
        <text x={104} y={boundary + 19} className="fill-brand font-mono text-[11px]">signed token, infra:&lt;id&gt;</text>
      </g>

      <text x={8} y={accountTop - 8} className={LABEL}>YOUR AWS ACCOUNT</text>
      <rect x={8} y={accountTop} width={328} height={accountEnd - accountTop} rx={10} className="fill-surface-1 stroke-border" />
      <SvgBox x={20} y={roleY} w={304} h={boxHeight(ROLE)} box={ROLE} accent />
      {YOURS.map((b, i) => (
        <SvgBox key={b.title} x={20 + (i % 2) * 156} y={gridY + Math.floor(i / 2) * 58} w={148} h={50} box={b} />
      ))}
      <text x={20} y={accountEnd - 12} className={SUB}>Created by Terraform through the role.</text>

    </svg>
  );
}

export function ArchitectureDiagram() {
  return (
    <figure className="arch min-w-0">
      <div className="sm:rounded-lg sm:border sm:border-border sm:bg-background sm:p-5">
        <Wide />
        <Narrow />
      </div>
      <figcaption className="mt-3 space-y-1 text-xs text-muted-foreground">
        <p>
          <span className="font-medium text-brand">The arrow</span> is the only way Launchpad reaches your account: a token signed for your
          infrastructure, which AWS STS exchanges for a short session on the role. Builds, images and URLs all run on your side of the line.
        </p>
      </figcaption>
      <details className="mt-3 rounded-md border border-border bg-surface-1 px-4 py-3 text-sm">
        <summary className="text-sm font-medium text-foreground">Read the diagram as text</summary>
        <div className="mt-3 grid gap-6 sm:grid-cols-2">
          <div>
            <h3 className="text-xs font-medium text-muted-foreground">In Launchpad</h3>
            <ul className="mt-2 space-y-1.5 text-muted-foreground">
              {LAUNCHPAD.map((b) => (
                <li key={b.title}>
                  <span className="text-foreground">{b.title}</span>: {b.sub?.join(' ')}
                </li>
              ))}
            </ul>
          </div>
          <div>
            <h3 className="text-xs font-medium text-muted-foreground">In your account</h3>
            <ul className="mt-2 space-y-1.5 text-muted-foreground">
              {[ROLE, ...YOURS].map((b) => (
                <li key={b.title}>
                  <span className="text-foreground">{b.title}</span>: {b.sub?.join(' ')}
                </li>
              ))}
            </ul>
          </div>
        </div>
        <p className="mt-4 text-muted-foreground">
          The control plane signs a 5-minute token for your infrastructure and calls sts:AssumeRoleWithWebIdentity on LaunchpadDeploymentRole;
          AWS checks it against the issuer’s public keys and your trust policy. That is the only path into your account. Older connections call
          sts:AssumeRole with your ExternalId instead. CodeBuild in your account builds each image and pushes it to your ECR repository.
        </p>
      </details>
    </figure>
  );
}
