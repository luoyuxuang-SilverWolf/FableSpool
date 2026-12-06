import type { RepairProjectDetail, RepairReport, RepairReportCheck } from '@/types/api';

export type RepairRole = keyof RepairProjectDetail['preview'];

export function reportForRole(project: RepairProjectDetail | undefined, role: RepairRole) {
  return project?.versions[role]?.report ?? (role === 'original' ? project?.report : null);
}

export function repairMarkers(project: RepairProjectDetail | undefined, role: RepairRole) {
  const report = reportForRole(project, role);
  const metrics = role === 'original' ? report?.before : report?.placement?.metrics ?? report?.after;
  return metrics?.markers ?? report?.markers ?? report?.issues;
}

export function reportDimensions(report: RepairReport, role: RepairRole) {
  return (role === 'original' ? report.before : report.after)?.dimensions_mm ?? report.dimensions_mm;
}

export function repairChecks(report: RepairReport, role: RepairRole): RepairReportCheck[] {
  const metrics = role === 'original' ? report.before : report.after;
  if (!metrics) {
    if (Array.isArray(report.checks)) return report.checks;
    return Object.entries(report.checks ?? {}).map(([id, value]) => value && typeof value === 'object'
      ? { id, ...(value as RepairReportCheck) } : { id, label: id, status: String(value) });
  }

  const checks: RepairReportCheck[] = [];
  const add = (label: string, passed: boolean | undefined, message?: string) => {
    checks.push({ id: label, label, status: passed === undefined ? 'unmeasured' : passed ? 'passed' : 'attention', message });
  };
  const topology: Array<[string, number | undefined]> = [
    ['边界边', metrics.boundary_edges], ['非流形边', metrics.nonmanifold_edges], ['非流形顶点', metrics.nonmanifold_vertices],
    ['退化面', metrics.degenerate_faces], ['法线不一致', metrics.inconsistent_normals], ['重复面', metrics.duplicates],
  ];
  for (const [label, count] of topology) {
    if (count !== undefined) add(label, count === 0, `${count} 个`);
  }
  const intersection = metrics.intersection_check;
  if (intersection) {
    checks.push({ id: 'intersection', label: '自相交',
      status: intersection.status === 'incomplete' ? 'warning' : intersection.found_pairs ? 'attention' : 'passed',
      message: `${intersection.status === 'incomplete' ? '检查未完成，' : ''}已发现 ${intersection.found_pairs} 对（部件间 ${intersection.between_parts ?? 0} 对）。` });
  }
  const wall = metrics.wall;
  add('薄壁采样', wall?.samples ? wall.thin_samples === 0 : undefined, wall?.samples
    ? `采样 ${wall.samples} 处，薄壁 ${wall.thin_samples ?? 0} 处${wall.min_mm == null ? '' : `，最薄 ${wall.min_mm} mm`}。`
    : wall?.reason);

  const current = (role === 'original' ? metrics : report.placement?.metrics ?? metrics).orientation?.current;
  const suggested = metrics.orientation?.suggested;
  const describe = (option: NonNullable<typeof suggested>) =>
    `${option.axis}${option.sign > 0 ? '+' : '−'}，悬垂 ${option.overhang_pct}%`;
  const placement = [current && `当前 ${report.placement && role !== 'original' ? `${report.placement.direction}，悬垂 ${current.overhang_pct}%` : describe(current)}`,
    suggested && `建议 ${describe(suggested)}`].filter(Boolean).join('。');
  add('A1 成型空间与摆放', current?.fits_a1 ?? metrics.fits_a1, placement || undefined);

  const measured = metrics.measurements;
  const hasTarget = measured?.target_mm?.some((value) => value !== null);
  add('目标尺寸与公差', hasTarget ? measured?.dimensions_passed : undefined, hasTarget
    ? `目标 ${measured?.target_mm?.map((value) => value ?? '—').join(' × ')} mm，公差 ±${measured?.tolerance_mm} mm。`
    : '当前未指定目标尺寸。');
  const bore = metrics.bore;
  const samples = bore?.sampled_diameters_mm ?? [];
  add('中心通孔', bore?.passed, bore
    ? `目标 ${bore.target_mm} mm${samples.length ? `，采样 ${Math.min(...samples).toFixed(2)}–${Math.max(...samples).toFixed(2)} mm` : ''}${bore.open === false ? '，通孔受阻' : ''}。`
    : '当前未指定目标孔径。');

  if (role !== 'original') {
    if (report.surface) add('曲面保形', report.surface.passed,
      `P95 阈值 ${report.surface.p95_limit_mm ?? '—'} mm，最大偏差阈值 ${report.surface.max_sample_limit_mm ?? '—'} mm。`);
    if (report.readback) add('STL 回读', report.readback.matched && report.readback.closed);
    if (report['3mf'] || report['3mf_issue']) add('3MF 回读', !report['3mf_issue'],
      report['3mf_issue'] ?? `${report['3mf']?.parts} 个部件`);
  }
  return checks;
}
