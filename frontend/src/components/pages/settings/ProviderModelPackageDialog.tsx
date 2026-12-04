import { useId, useRef, useState } from "react";
import { FileUp, Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import { API } from "@/api";
import { Button } from "@/components/ui/button";
import { Dialog, DialogBody, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { useCapabilitiesStore } from "@/stores/capabilities-store";
import type { CustomProviderInfo } from "@/types";
import { errMsg } from "@/utils/async";
import { CANVASPRO_MODEL_PACKAGE_URL } from "./canvasproPackage";

interface PendingPackage {
  document: unknown;
  baseUrl: string;
}

function readBaseUrl(document: unknown): string {
  if (typeof document !== "object" || document === null || !("base_url" in document) || typeof document.base_url !== "string") {
    throw new Error("base_url");
  }
  return document.base_url.trim().replace(/\/+$/, "");
}

export function ProviderModelPackageImport({ existing, draftKey, draftBaseUrl, disabled, onSaved }: {
  existing?: CustomProviderInfo | null;
  draftKey: string;
  draftBaseUrl: string;
  disabled: boolean;
  onSaved: (provider: CustomProviderInfo, appliedDraftKey?: string) => void;
}) {
  const { t } = useTranslation("dashboard");
  const fileInput = useRef<HTMLInputElement>(null);
  const importing = useRef(false);
  const keyId = useId();
  const [pending, setPending] = useState<PendingPackage | null>(null);
  const [key, setKey] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [importedName, setImportedName] = useState<string | null>(null);

  function closeKeyDialog() {
    setPending(null);
    setKey("");
    setError(null);
  }

  async function apply(pack: PendingPackage, apiKey: string, appliedDraftKey?: string) {
    const result = await API.importProviderModelPackage({
      package: pack.document,
      provider_id: existing?.id,
      api_key: apiKey || undefined,
    });
    if ("needs_key" in result) {
      setPending(pack);
      return;
    }
    useCapabilitiesStore.getState().invalidate();
    closeKeyDialog();
    setImportedName(result.display_name);
    onSaved(result, appliedDraftKey);
  }

  async function importFile(file: File) {
    if (importing.current || disabled) return;
    importing.current = true;
    setBusy(true);
    setError(null);
    setImportedName(null);
    try {
      if (file.size > 2 * 1024 * 1024) throw new Error(t("cp_package_invalid", { reason: "2 MiB" }));
      let pack: PendingPackage;
      try {
        const document: unknown = JSON.parse((await file.text()).replace(/^\uFEFF/, ""));
        pack = { document, baseUrl: readBaseUrl(document) };
      } catch {
        throw new Error(t("cp_package_invalid", { reason: "JSON" }));
      }
      const matchingDraftKey = pack.baseUrl === draftBaseUrl.trim().replace(/\/+$/, "") ? draftKey : "";
      await apply(pack, matchingDraftKey, matchingDraftKey);
    } catch (err) {
      setError(errMsg(err));
    } finally {
      importing.current = false;
      setBusy(false);
    }
  }

  async function submitKey() {
    if (!pending || !key.trim() || importing.current || disabled) return;
    importing.current = true;
    setBusy(true);
    setError(null);
    try {
      await apply(pending, key.trim());
    } catch (err) {
      setError(errMsg(err));
    } finally {
      importing.current = false;
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col items-start gap-2">
      <div className="flex flex-wrap items-center gap-3">
        <Input
          ref={fileInput}
          type="file"
          className="sr-only"
          tabIndex={-1}
          aria-label={t("cp_package_file")}
          accept=".json,application/json"
          disabled={disabled || busy}
          onChange={(event) => {
            const file = event.currentTarget.files?.[0];
            event.currentTarget.value = "";
            if (file) void importFile(file);
          }}
        />
        <Button variant="outline" size="sm" disabled={disabled || busy} onClick={() => fileInput.current?.click()}>
          {busy ? <Loader2 aria-hidden data-icon="inline-start" className="animate-spin" /> : <FileUp aria-hidden data-icon="inline-start" />}
          {t(busy ? "cp_package_importing" : "cp_package_import")}
        </Button>
        <a className="text-sm text-primary underline" href={CANVASPRO_MODEL_PACKAGE_URL} download>{t("cp_package_download")}</a>
      </div>
      {importedName && <p role="status" className="text-sm text-muted-foreground">{t("cp_package_imported", { name: importedName })}</p>}
      {error && !pending && <p role="alert" className="text-sm text-destructive">{error}</p>}

      <Dialog open={pending !== null} onOpenChange={(open) => { if (!open && !busy) closeKeyDialog(); }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("fill_api_key")}</DialogTitle>
            <DialogDescription>{t("cp_package_enter_key", { url: pending?.baseUrl })}</DialogDescription>
          </DialogHeader>
          <DialogBody>
            <div className="flex flex-col gap-2">
              <label htmlFor={keyId}>API Key</label>
              <Input id={keyId} type="password" autoComplete="off" value={key} disabled={busy}
                onChange={(event) => setKey(event.target.value)} />
              {error && <p role="alert" className="text-destructive">{error}</p>}
            </div>
          </DialogBody>
          <DialogFooter>
            <Button disabled={busy || !key.trim()} onClick={() => void submitKey()}>
              {t(busy ? "cp_package_importing" : "cp_package_import")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
