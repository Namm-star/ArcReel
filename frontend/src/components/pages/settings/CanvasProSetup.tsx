import { useId, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { API } from "@/api";
import { DetailPane } from "@/components/shared/master-detail/DetailPane";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useCapabilitiesStore } from "@/stores/capabilities-store";
import type { CustomProviderInfo } from "@/types";
import { errMsg } from "@/utils/async";
import { CANVASPRO_BASE_URL, CANVASPRO_MODEL_PACKAGE_URL } from "./canvasproPackage";

export function CanvasProSetup({ onSaved }: { onSaved: (provider: CustomProviderInfo) => void }) {
  const { t } = useTranslation("dashboard");
  const keyId = useId();
  const [apiKey, setApiKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function enable(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const key = apiKey.trim();
    if (!key || busy) return;
    setBusy(true);
    setError(null);
    try {
      const response = await fetch(CANVASPRO_MODEL_PACKAGE_URL);
      if (!response.ok) throw new Error(t("cp_canvaspro_package_unavailable"));
      const pack: unknown = await response.json();
      if (typeof pack !== "object" || pack === null || !("base_url" in pack) || pack.base_url !== CANVASPRO_BASE_URL) {
        throw new Error(t("cp_canvaspro_package_unavailable"));
      }
      const provider = await API.importProviderModelPackage({ package: pack, api_key: key });
      if ("needs_key" in provider) throw new Error(t("fill_api_key"));
      setApiKey("");
      useCapabilitiesStore.getState().invalidate();
      onSaved(provider);
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <DetailPane header={<h2 className="text-lg font-semibold">CanvasProAI</h2>}>
      <form className="flex max-w-lg flex-col items-start gap-4 p-6" onSubmit={(event) => void enable(event)}>
        <p className="text-sm text-muted-foreground">{t("cp_canvaspro_setup_description")}</p>
        <div className="flex w-full flex-col gap-2">
          <label htmlFor={keyId} className="text-sm font-medium">API Key</label>
          <Input id={keyId} type="password" autoComplete="off" value={apiKey} disabled={busy}
            onChange={(event) => setApiKey(event.target.value)} />
        </div>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        <Button type="submit" disabled={busy || !apiKey.trim()}>
          {t(busy ? "cp_package_importing" : "cp_canvaspro_enable")}
        </Button>
      </form>
    </DetailPane>
  );
}
