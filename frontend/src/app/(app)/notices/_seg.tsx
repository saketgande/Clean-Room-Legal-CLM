"use client";

/* Segmented control shared by the Notices sections: now the sliding-thumb Segmented from _apple. */

import { Segmented } from "./_apple";

export function Seg<T extends string>({ options, value, onChange, label }: {
  options: { id: T; label: string; count?: number | null }[];
  value: T;
  onChange: (id: T) => void;
  label: string;
}) {
  return <Segmented items={options} value={value} onChange={onChange} label={label} size="sm" />;
}
