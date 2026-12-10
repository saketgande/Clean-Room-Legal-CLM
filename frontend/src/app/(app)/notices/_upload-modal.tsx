"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { noticesApi } from "@/lib/endpoints";
import { Button, Field, Input, MessageBar, Modal, Select } from "@/components/ui";
import { useToast } from "@/components/toast";
import { RECEIVED_VIA_LABEL } from "./shared";
import type { NoticeReceivedVia } from "@/lib/types";

const today = () => new Date().toISOString().slice(0, 10);

export function UploadModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const router = useRouter();
  const qc = useQueryClient();
  const { notify } = useToast();
  const [file, setFile] = useState<File | null>(null);
  const [via, setVia] = useState<NoticeReceivedVia>("email");
  const [receivedOn, setReceivedOn] = useState(today());
  const [servedOn, setServedOn] = useState("");

  const upload = useMutation({
    mutationFn: () => noticesApi.upload(file as File, { received_via: via, received_on: receivedOn, served_on: servedOn || undefined }),
    onSuccess: (n) => {
      qc.invalidateQueries({ queryKey: ["notices"] });
      notify("Notice uploaded. Aegis is reading it.", "success");
      onClose();
      router.push(`/notices/${n.id}`);
    },
  });

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Upload notice"
      footer={
        <>
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button disabled={!file || !receivedOn || upload.isPending} onClick={() => upload.mutate()}>
            {upload.isPending ? "Uploading…" : "Upload"}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        {upload.isError && <MessageBar intent="error">{upload.error instanceof Error ? upload.error.message : "Upload failed."}</MessageBar>}
        <Field label="File" hint="PDF, image or text.">
          <Input type="file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        </Field>
        <Field label="Received via">
          <Select value={via} onChange={(e) => setVia(e.target.value as NoticeReceivedVia)}>
            {Object.entries(RECEIVED_VIA_LABEL).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </Select>
        </Field>
        <Field label="Received on"><Input type="date" value={receivedOn} onChange={(e) => setReceivedOn(e.target.value)} /></Field>
        <Field label="Served on (optional)"><Input type="date" value={servedOn} onChange={(e) => setServedOn(e.target.value)} /></Field>
      </div>
    </Modal>
  );
}
