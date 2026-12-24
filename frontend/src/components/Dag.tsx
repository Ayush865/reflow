import {
  Background,
  Controls,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import { useMemo, type ReactNode } from "react";
import type { Lineage } from "../api/types";
import { ruleLabel } from "../lib/format";

export interface DagMark {
  impacted: boolean;
  detail: ReactNode;
  label: string;
}

type ModelNode = Node<{ [key: string]: unknown } & DagMark & { model: string; selected: boolean }>;

function ModelBox({ data }: NodeProps<ModelNode>) {
  const tone = data.impacted ? "border-rebuild border-2" : "border-line border";
  return (
    <>
      <Handle type="target" position={Position.Left} isConnectable={false} />
      <button
        type="button"
        aria-label={data.label}
        aria-pressed={data.selected}
        className={`${tone} block w-60 rounded bg-surface px-2 py-1.5 text-left aria-pressed:bg-sunken`}
      >
        <span className="block truncate font-semibold" title={data.model}>
          {data.model}
        </span>
        <span className={`block text-xs ${data.impacted ? "text-rebuild" : "text-dim"}`}>{data.detail}</span>
      </button>
      <Handle type="source" position={Position.Right} isConnectable={false} />
    </>
  );
}

const nodeTypes = { model: ModelBox };

/** Longest path from any root, which places every edge left to right. */
export function depths(lineage: Lineage): Map<string, number> {
  const out = new Map(lineage.nodes.map((n) => [n.model_id, 0]));
  for (let pass = 0; pass < lineage.nodes.length; pass += 1) {
    let moved = false;
    for (const e of lineage.edges) {
      const depth = (out.get(e.upstream) ?? 0) + 1;
      if (depth > (out.get(e.downstream) ?? 0)) {
        out.set(e.downstream, depth);
        moved = true;
      }
    }
    if (!moved) break;
  }
  return out;
}

interface Props {
  lineage: Lineage;
  mark: (model: string) => DagMark;
  impactedEdges?: Set<string>;
  selected?: string;
  onSelect: (model: string) => void;
}

export default function Dag({ lineage, mark, impactedEdges, selected, onSelect }: Props) {
  const depth = useMemo(() => depths(lineage), [lineage]);
  const filled = new Map<number, number>();
  const nodes: ModelNode[] = lineage.nodes.map(({ model_id }) => {
    const column = depth.get(model_id) ?? 0;
    const row = filled.get(column) ?? 0;
    filled.set(column, row + 1);
    return {
      id: model_id,
      type: "model",
      position: { x: column * 400, y: row * 90 },
      data: { ...mark(model_id), model: model_id, selected: selected === model_id },
    };
  });
  const edges: Edge[] = lineage.edges.map((e) => {
    const id = `${e.upstream}>${e.downstream}`;
    const impacted = impactedEdges?.has(id) ?? false;
    const span = (depth.get(e.downstream) ?? 0) - (depth.get(e.upstream) ?? 0);
    return {
      id,
      source: e.upstream,
      target: e.downstream,
      label: ruleLabel(e.rule),
      className: impacted ? "impacted" : undefined,
      markerEnd: { type: MarkerType.ArrowClosed },
      // Long edges pass behind the labels of the short ones they cross.
      zIndex: -span,
    };
  });
  return (
    <div className="h-80 rounded border border-line lg:h-96">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        fitView
        minZoom={0.05}
        zoomOnScroll={false}
        preventScrolling={false}
        nodesDraggable={false}
        nodesConnectable={false}
        nodesFocusable={false}
        edgesFocusable={false}
        onNodeClick={(_, node) => onSelect(node.id)}
        aria-label="Model dependency graph"
      >
        <Background />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}
