"use client";

import { useState } from "react";
import { Modal } from "./ui/modal";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { formatCurrency, formatPercentValue, realizedProfit, todayInShanghai } from "@/services/fund";
import type { HoldingItem, HoldingCreate, SellFormData } from "@/services/fund";

interface TradeModalProps {
  open: boolean;
  mode: "sell" | "edit";
  holding: HoldingItem;
  onClose: () => void;
  onConfirmSell: (id: number, data: SellFormData) => void;
  onConfirmEdit: (id: number, data: HoldingCreate) => void;
}

export function TradeModal({
  open,
  mode,
  holding,
  onClose,
  onConfirmSell,
  onConfirmEdit,
}: TradeModalProps) {
  const today = todayInShanghai();
  const initialSellNav = holding.current_nav != null ? String(holding.current_nav) : "";
  const formKey = `${mode}:${holding.id}`;
  const [formOwner, setFormOwner] = useState(formKey);

  // ── Sell form state ──
  const [sellDate, setSellDate] = useState(today);
  const [sellNav, setSellNav] = useState(initialSellNav);
  const [useManualAmount, setUseManualAmount] = useState(false);
  const [sellAmount, setSellAmount] = useState("");

  // ── Edit form state ──
  const [buyDate, setBuyDate] = useState(holding.buy_date);
  const [buyAmount, setBuyAmount] = useState(String(holding.buy_amount));
  const [buyNav, setBuyNav] = useState(String(holding.buy_nav));
  const [shares, setShares] = useState(String(holding.shares));
  const [fee, setFee] = useState(holding.fee != null ? String(holding.fee) : "");
  const [notes, setNotes] = useState(holding.notes ?? "");

  // 弹窗实例复用时，仅在持仓或模式切换后重置两组表单，保留同一笔的用户输入。
  if (formOwner !== formKey) {
    setFormOwner(formKey);
    setSellDate(today);
    setSellNav(initialSellNav);
    setUseManualAmount(false);
    setSellAmount("");
    setBuyDate(holding.buy_date);
    setBuyAmount(String(holding.buy_amount));
    setBuyNav(String(holding.buy_nav));
    setShares(String(holding.shares));
    setFee(holding.fee != null ? String(holding.fee) : "");
    setNotes(holding.notes ?? "");
  }

  // Auto-calc sell amount from shares × sell NAV (preview; backend is authoritative)
  const sellNavNum = parseFloat(sellNav);
  const sellNavValid = Number.isFinite(sellNavNum) && sellNavNum > 0;
  const sharesNum = holding.shares;
  const autoAmount =
    sellNavValid && sharesNum > 0
      ? Math.round(sharesNum * sellNavNum * 100) / 100
      : 0;

  // Preview P&L using effective amount
  const cost = holding.cost;
  const manualAmountNum = parseFloat(sellAmount);
  const manualAmountValid = Number.isFinite(manualAmountNum) && manualAmountNum > 0;
  const effectiveAmount = useManualAmount
    ? manualAmountValid
      ? manualAmountNum
      : 0
    : autoAmount;
  // 成本缺失不能补零，否则会把全部卖出金额误报为盈利。
  const preview = effectiveAmount > 0 && cost != null ? realizedProfit(cost, effectiveAmount) : null;
  const canConfirmSell = Boolean(sellDate) && sellNavValid && effectiveAmount > 0;

  const handleToggleManualAmount = (checked: boolean) => {
    setUseManualAmount(checked);
    if (checked && !sellAmount && autoAmount > 0) {
      setSellAmount(autoAmount.toFixed(2));
    }
  };

  const handleConfirmSell = () => {
    onConfirmSell(holding.id, {
      sell_date: sellDate,
      sell_amount: useManualAmount ? manualAmountNum : null,
      sell_nav: sellNavNum,
    });
  };

  const handleConfirmEdit = () => {
    onConfirmEdit(holding.id, {
      fund_code: holding.fund_code,
      fund_name: holding.fund_name,
      fund_type: holding.fund_type,
      buy_date: buyDate,
      buy_amount: parseFloat(buyAmount) || 0,
      buy_nav: parseFloat(buyNav) || 0,
      shares: parseFloat(shares) || 0,
      fee: parseFloat(fee) || 0,
      notes,
    });
  };

  // ── Sell mode ──
  if (mode === "sell") {
    return (
      <Modal open={open} onClose={onClose} title="卖出持仓">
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
            <span className="font-medium">{holding.current_nav?.toFixed(4) ?? "—"}</span>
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
              onChange={(e) => setSellNav(e.target.value)}
              placeholder="自动填入当前净值"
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
        </div>

        {/* Actions */}
        <div className="mt-5 flex gap-3">
          <Button
            variant="outline"
            onClick={onClose}
            className="flex-1 h-10 rounded-xl"
          >
            取消
          </Button>
          <Button
            onClick={handleConfirmSell}
            disabled={!canConfirmSell}
            className="flex-1 h-10 rounded-xl bg-red-600 text-white hover:bg-red-700"
          >
            确认卖出
          </Button>
        </div>
      </Modal>
    );
  }

  // ── Edit mode ──
  return (
    <Modal open={open} onClose={onClose} title="编辑持仓">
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
              type="number"
              step="0.01"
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
      </div>

      <div className="mt-5 flex gap-3">
        <Button
          variant="outline"
          onClick={onClose}
          className="flex-1 h-10 rounded-xl"
        >
          取消
        </Button>
        <Button
          onClick={handleConfirmEdit}
          disabled={!buyDate || !buyAmount || !buyNav || !shares}
          className="flex-1 h-10 rounded-xl bg-foreground text-background hover:bg-foreground/90"
        >
          保存修改
        </Button>
      </div>
    </Modal>
  );
}
