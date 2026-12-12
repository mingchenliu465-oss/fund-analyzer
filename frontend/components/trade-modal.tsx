"use client";

import { useRef, useState } from "react";
import { Modal } from "./ui/modal";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import {
  formatCurrency,
  formatPercentValue,
  parsePositiveNumber,
  realizedProfit,
  todayInShanghai,
  validateHoldingEditForm,
  validateSellForm,
} from "@/services/fund";
import type { HoldingItem, HoldingCreate, SellFormData } from "@/services/fund";

interface TradeModalProps {
  open: boolean;
  mode: "sell" | "edit";
  holding: HoldingItem;
  onClose: () => void;
  onConfirmSell: (id: number, data: SellFormData) => Promise<void> | void;
  onConfirmEdit: (id: number, data: HoldingCreate) => Promise<void> | void;
}

export function TradeModal(props: TradeModalProps) {
  // 切换持仓或模式时重建表单，隔离旧提交的状态与错误。
  return <TradeForm key={`${props.mode}:${props.holding.id}`} {...props} />;
}

function TradeForm({
  open,
  mode,
  holding,
  onClose,
  onConfirmSell,
  onConfirmEdit,
}: TradeModalProps) {
  const today = todayInShanghai();
  const initialSellNav = holding.current_nav != null ? String(holding.current_nav) : "";
  const [submitting, setSubmitting] = useState(false);
  const submittingRef = useRef(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  // ── Sell form state ──
  const [sellDate, setSellDate] = useState(today);
  const [sellNav, setSellNav] = useState(initialSellNav);
  const [sellNavTouched, setSellNavTouched] = useState(false);
  const [useManualAmount, setUseManualAmount] = useState(false);
  const [sellAmount, setSellAmount] = useState("");

  // ── Edit form state ──
  const [buyDate, setBuyDate] = useState(holding.buy_date);
  const [buyAmount, setBuyAmount] = useState(String(holding.buy_amount));
  const [buyNav, setBuyNav] = useState(String(holding.buy_nav));
  const [shares, setShares] = useState(String(holding.shares));
  const [fee, setFee] = useState(holding.fee != null ? String(holding.fee) : "");
  const [notes, setNotes] = useState(holding.notes ?? "");

  const handleClose = () => {
    if (!submittingRef.current) onClose();
  };

  const submit = async (confirm: () => Promise<void> | void) => {
    if (submittingRef.current) return;
    submittingRef.current = true;
    setSubmitting(true);
    setSubmitError(null);
    try {
      await confirm();
    } catch (err) {
      setSubmitError(err instanceof Error ? err.message : "提交失败，请稍后重试");
    } finally {
      submittingRef.current = false;
      setSubmitting(false);
    }
  };

  // Auto-calc sell amount from shares × sell NAV (preview; backend is authoritative)
  const sellNavNum = parsePositiveNumber(sellNav);
  const sharesNum = holding.shares;
  const calculatedAmount =
    sellNavNum != null && sharesNum > 0
      ? Math.round(sharesNum * sellNavNum * 100) / 100
      : 0;
  const autoAmount = Number.isFinite(calculatedAmount) ? calculatedAmount : 0;

  // Preview P&L using effective amount
  const cost = holding.cost;
  const effectiveAmount = useManualAmount ? (parsePositiveNumber(sellAmount) ?? 0) : autoAmount;
  // 成本缺失不能补零，否则会把全部卖出金额误报为盈利。
  const preview = effectiveAmount > 0 && cost != null ? realizedProfit(cost, effectiveAmount) : null;

  const handleToggleManualAmount = (checked: boolean) => {
    setUseManualAmount(checked);
    if (checked && !sellAmount && autoAmount > 0) {
      setSellAmount(autoAmount.toFixed(2));
    }
  };

  // ── Sell mode ──
  if (mode === "sell") {
    const sell = validateSellForm(
      { sellDate, sellNav, useManualAmount, sellAmount, buyDate: holding.buy_date },
      today,
    );
    const canConfirmSell = "value" in sell && effectiveAmount > 0;
    const error = "error" in sell ? sell.error : effectiveAmount > 0 ? submitError : "卖出金额必须大于 0";
    // 当前净值缺失、用户还没填时不是用户填错：中性提示，不用红字报错。
    // 用户动过该字段（清空/填无效值）后恢复红色校验提示。
    const navMissingHint =
      holding.current_nav == null && sellNav.trim() === "" && !sellNavTouched
        ? "当前净值暂不可用，请手动填写卖出净值（按实际到账额登记时同样需要卖出净值）。"
        : null;
    const displayError =
      navMissingHint && error === "卖出净值必须大于 0" ? null : error;
    const handleConfirmSell = () => {
      if (!canConfirmSell || "error" in sell) return;
      return submit(() => onConfirmSell(holding.id, sell.value));
    };

    return (
      <Modal open={open} onClose={handleClose} title="卖出持仓">
        {/* Holding context */}
        <div className="mb-4 rounded-xl border border-border bg-muted/30 p-3 space-y-1.5 text-sm">
          <div className="flex justify-between">
            <span className="text-muted-foreground">基金</span>
            <span className="font-medium">{holding.fund_name}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-muted-foreground">持仓成本</span>
            <span className="font-medium">
              {cost != null ? `¥${cost.toLocaleString()}` : "不可用"}
            </span>
          </div>
          <div className="flex justify-between">
            <span className="text-muted-foreground">当前净值</span>
            <span className="font-medium">
              {holding.current_nav?.toFixed(4) ?? (
                <span className="text-muted-foreground">不可用</span>
              )}
            </span>
          </div>
          <div className="flex justify-between">
            <span className="text-muted-foreground">持仓市值</span>
            <span className="font-medium">
              {holding.current_value != null ? `¥${holding.current_value.toLocaleString()}` : "不可用"}
            </span>
          </div>
        </div>

        {/* Sell form */}
        <div className="space-y-3">
          <div>
            <label className="text-xs text-muted-foreground">卖出日期</label>
            <Input
              type="date"
              min={holding.buy_date}
              max={today}
              value={sellDate}
              onChange={(e) => setSellDate(e.target.value)}
              className="mt-1 h-10 rounded-xl"
            />
          </div>
          <div>
            <label className="text-xs text-muted-foreground">卖出净值</label>
            <Input
              type="number"
              step="0.0001"
              value={sellNav}
              onChange={(e) => {
                setSellNavTouched(true);
                setSellNav(e.target.value);
              }}
              placeholder={holding.current_nav == null ? "当前净值不可用，手动填写" : "自动填入当前净值"}
              className="mt-1 h-10 rounded-xl"
            />
          </div>
          <div>
            <label className="text-xs text-muted-foreground">卖出金额</label>
            <Input
              readOnly
              value={autoAmount > 0 ? autoAmount.toFixed(2) : ""}
              placeholder="份额 × 卖出净值，自动计算"
              className="mt-1 h-10 rounded-xl"
            />
            <label className="mt-2 flex items-center gap-2 text-xs text-muted-foreground">
              <input
                type="checkbox"
                checked={useManualAmount}
                onChange={(e) => handleToggleManualAmount(e.target.checked)}
              />
              按实际到账额登记
            </label>
            {useManualAmount && (
              <Input
                type="number"
                step="0.01"
                value={sellAmount}
                onChange={(e) => setSellAmount(e.target.value)}
                placeholder="填写实际到账金额"
                className="mt-2 h-10 rounded-xl"
              />
            )}
          </div>

          {/* P&L preview */}
          {preview != null && (
            <div
              className={`rounded-xl p-3 text-center text-sm font-medium ${
                preview.profit > 0
                  ? "bg-red-50 text-red-700 dark:bg-red-950 dark:text-red-300"
                  : preview.profit < 0
                    ? "bg-green-50 text-green-700 dark:bg-green-950 dark:text-green-300"
                    : "bg-muted text-muted-foreground"
              }`}
            >
              预估实现盈亏：{preview.profit > 0 ? "+" : preview.profit < 0 ? "-" : ""}{formatCurrency(Math.abs(preview.profit))}
              {preview.profitPct != null && ` (${formatPercentValue(preview.profitPct)})`}
            </div>
          )}
          {effectiveAmount > 0 && cost == null && (
            <p className="text-sm text-muted-foreground">成本数据不可用，无法预估实现盈亏</p>
          )}
          {navMissingHint && !displayError && (
            <p className="text-xs text-muted-foreground">{navMissingHint}</p>
          )}
          {displayError && <p role="alert" className="text-xs text-red-600 dark:text-red-400">{displayError}</p>}
        </div>

        {/* Actions */}
        <div className="mt-5 flex gap-3">
          <Button
            variant="outline"
            onClick={handleClose}
            disabled={submitting}
            className="flex-1 h-10 rounded-xl"
          >
            取消
          </Button>
          <Button
            onClick={handleConfirmSell}
            disabled={submitting || !canConfirmSell}
            className="flex-1 h-10 rounded-xl bg-red-600 text-white hover:bg-red-700"
          >
            {submitting ? "处理中…" : "确认卖出"}
          </Button>
        </div>
      </Modal>
    );
  }

  // ── Edit mode ──
  const edit = validateHoldingEditForm({ buyDate, buyAmount, buyNav, shares, fee }, today);
  const error = "error" in edit ? edit.error : submitError;
  const handleConfirmEdit = () => {
    if ("error" in edit) return;
    return submit(() => onConfirmEdit(holding.id, {
      fund_code: holding.fund_code,
      fund_name: holding.fund_name,
      fund_type: holding.fund_type,
      ...edit.value,
      notes,
    }));
  };

  return (
    <Modal open={open} onClose={handleClose} title="编辑持仓">
      <div className="space-y-3">
        <div className="rounded-xl border border-border bg-muted/30 p-3 text-sm">
          <span className="text-muted-foreground">基金：</span>
          <span className="font-medium">{holding.fund_name}</span>
          <span className="ml-2 text-xs text-muted-foreground">{holding.fund_code}</span>
        </div>

        <div>
          <label className="text-xs text-muted-foreground">买入日期</label>
          <Input
            type="date"
            max={today}
            value={buyDate}
            onChange={(e) => setBuyDate(e.target.value)}
            className="mt-1 h-10 rounded-xl"
          />
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="text-xs text-muted-foreground">买入金额 (¥)</label>
            <Input
              type="number"
              step="0.01"
              value={buyAmount}
              onChange={(e) => setBuyAmount(e.target.value)}
              className="mt-1 h-10 rounded-xl"
            />
          </div>
          <div>
            <label className="text-xs text-muted-foreground">买入净值</label>
            <Input
              type="number"
              step="0.0001"
              value={buyNav}
              onChange={(e) => setBuyNav(e.target.value)}
              className="mt-1 h-10 rounded-xl"
            />
          </div>
          <div>
            <label className="text-xs text-muted-foreground">份额</label>
            <Input
              type="number"
              step="0.01"
              value={shares}
              onChange={(e) => setShares(e.target.value)}
              className="mt-1 h-10 rounded-xl"
            />
          </div>
          <div>
            <label className="text-xs text-muted-foreground">手续费</label>
            <Input
              type="text"
              inputMode="decimal"
              value={fee}
              onChange={(e) => setFee(e.target.value)}
              className="mt-1 h-10 rounded-xl"
            />
          </div>
        </div>
        <div>
          <label className="text-xs text-muted-foreground">备注</label>
          <Input
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="可选"
            className="mt-1 h-10 rounded-xl"
          />
        </div>
        {error && <p role="alert" className="text-xs text-red-600 dark:text-red-400">{error}</p>}
      </div>

      <div className="mt-5 flex gap-3">
        <Button
          variant="outline"
          onClick={handleClose}
          disabled={submitting}
          className="flex-1 h-10 rounded-xl"
        >
          取消
        </Button>
        <Button
          onClick={handleConfirmEdit}
          disabled={submitting || "error" in edit}
          className="flex-1 h-10 rounded-xl bg-foreground text-background hover:bg-foreground/90"
        >
          {submitting ? "处理中…" : "保存修改"}
        </Button>
      </div>
    </Modal>
  );
}
