import { useQueryClient } from "@tanstack/react-query";
import { QRCodeSVG } from "qrcode.react";
import { useEffect, useState, useRef } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { cancelScan, scanWechat } from "@/core/channels/api";
import { refreshChannelConnections } from "@/core/channels/hooks";

import { useAppText } from "./copy";
export default function Pair() {
  const [open, setOpen] = useState(false);
  const { say } = useAppText();
  const label = say("Scan with WeChat", "用微信扫码");
  return (
    <>
      <Button variant="outline" onClick={() => setOpen(true)}>
        {label}
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent aria-describedby={undefined}>
          <DialogTitle>{label}</DialogTitle>
          {open && <Scan />}
        </DialogContent>
      </Dialog>
    </>
  );
}
function Scan() {
  const client = useQueryClient();
  const { say, common } = useAppText();
  const [image, setImage] = useState("");
  const [phase, setPhase] = useState("");
  const send = useRef<((code: string) => void) | null>(null);
  const [code, setCode] = useState<string>();
  useEffect(() => {
    const ctrl = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let id: string | undefined;
    async function read(verify?: string) {
      try {
        const session = await scanWechat(ctrl.signal, id, verify);
        if (ctrl.signal.aborted) return;
        id = session.id;
        setImage(session.qrcode_content);
        setPhase(session.status);
        if (session.status === "confirmed") {
          refreshChannelConnections(client);
          id = undefined;
        } else if (session.status === "pending" || session.status === "scanned")
          timer = setTimeout(() => void read(), 2000);
        else if (session.status === "verification_required") setCode("");
      } catch {
        if (!ctrl.signal.aborted) setPhase("failed");
      }
    }
    send.current = (value) => {
      setPhase("");
      void read(value);
    };
    void read();
    return () => {
      ctrl.abort();
      clearTimeout(timer);
      if (id) void cancelScan(id).catch(() => undefined);
    };
  }, [client]);
  return (
    <>
      {(phase === "pending" || phase === "scanned") && image && (
        <QRCodeSVG value={image} marginSize={4} size={224} />
      )}
      {phase === "verification_required" ? (
        <label>
          {say("Verification code", "验证码")}
          <Input value={code} onChange={(e) => setCode(e.target.value)} />
          <Button
            disabled={!code?.match(/^\d{1,16}$/)}
            onClick={() => send.current?.(code ?? "")}
          >
            {say("Confirm", "确认")}
          </Button>
        </label>
      ) : (
        <p role="status">
          {phase === "confirmed"
            ? say("Connected", "已连接")
            : phase === "failed" || phase === "expired"
              ? say("Close and scan again.", "请关闭后重新扫码。")
              : phase === "scanned"
                ? say("Confirm in WeChat", "请在微信中确认")
                : !phase
                  ? common.loading
                  : ""}
        </p>
      )}
    </>
  );
}
