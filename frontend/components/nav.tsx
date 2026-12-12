"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { motion } from "framer-motion";
import { BarChart3, Beaker, PieChart, FileText, Home, Scale, Menu, X, Sparkles, History, FlaskConical, DatabaseZap } from "lucide-react";
import { useState } from "react";

const SERIF = "'Noto Serif CJK SC', 'Noto Serif SC', 'Songti SC', 'STSong', 'SimSun', serif";

const navGroups = [
  {
    title: "研究",
    items: [
      { href: "/", label: "首页", icon: Home },
      { href: "/fund", label: "基金分析", icon: BarChart3 },
      { href: "/compare", label: "基金对比", icon: Scale },
      { href: "/workbench", label: "研究工作台", icon: FlaskConical },
      { href: "/history-frequency", label: "历史频率", icon: History },
    ],
  },
  {
    title: "组合",
    items: [
      { href: "/portfolio", label: "我的组合", icon: PieChart },
      { href: "/portfolio-lab", label: "组合实验室", icon: Beaker },
      { href: "/insights", label: "组合洞察", icon: Sparkles },
      { href: "/review", label: "投资复盘", icon: FileText },
    ],
  },
  {
    title: "验证",
    items: [
      { href: "/backtest", label: "诚实回测", icon: History },
      { href: "/data-status", label: "数据状态", icon: DatabaseZap },
    ],
  },
];

export function Nav() {
  const pathname = usePathname();
  const [mobileOpen, setMobileOpen] = useState(false);

  const isActive = (href: string) => {
    if (href === "/") return pathname === "/";
    return pathname === href || pathname.startsWith(`${href}/`);
  };

  const renderNavGroups = (mode: "desktop" | "mobile") =>
    navGroups.map((group) => (
      <section key={group.title}>
        <h2 className="border-b border-foreground pb-2 text-xs font-semibold tracking-widest" style={{ fontFamily: SERIF }}>
          {group.title}
        </h2>
        {group.items.map((item) => {
          const active = isActive(item.href);
          return (
            <Link
              key={item.href}
              href={item.href}
              onClick={mode === "mobile" ? () => setMobileOpen(false) : undefined}
              aria-current={active ? "page" : undefined}
              className={`relative flex items-center gap-3 border-b border-border/70 py-3 text-sm transition-colors ${
                active
                  ? "font-semibold text-foreground"
                  : "font-normal text-muted-foreground hover:text-foreground"
              }`}
            >
              <item.icon className="h-4 w-4" strokeWidth={active ? 2 : 1.5} />
              {item.label}
              {mode === "desktop" && active && (
                <motion.div
                  layoutId="activeSidebarNav"
                  className="absolute inset-x-0 bottom-[-1px] h-0.5 bg-foreground"
                  transition={{ type: "spring", bounce: 0.2, duration: 0.6 }}
                />
              )}
            </Link>
          );
        })}
      </section>
    ));

  return (
    <>
      {/* Desktop sidebar */}
      <aside className="fixed left-0 top-0 z-40 hidden h-full w-56 flex-col border-r border-border bg-background lg:flex">
        <div className="flex h-20 shrink-0 items-center border-b-2 border-foreground px-5">
          <Link href="/" className="flex items-center gap-3">
            <div className="flex h-8 w-8 items-center justify-center border border-foreground bg-foreground">
              <span className="text-sm font-semibold text-background" style={{ fontFamily: SERIF }}>智</span>
            </div>
            <span className="text-xl font-semibold tracking-tight" style={{ fontFamily: SERIF }}>智投</span>
            <span className="text-xs font-medium tracking-wide text-muted-foreground">V4</span>
          </Link>
        </div>

        <nav className="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-5">
          {renderNavGroups("desktop")}
        </nav>

        <div className="shrink-0 border-t-2 border-foreground px-5 py-5">
          <div className="text-xs font-semibold tracking-wide" style={{ fontFamily: SERIF }}>Fund Analyzer</div>
          <div className="mt-2 text-xs leading-relaxed text-muted-foreground">
            数据来自 akshare 公开接口，可能有延迟或使用上次成功获取的快照，页面会相应标注。仅供参考，不构成投资建议。
          </div>
        </div>
      </aside>

      {/* Mobile header */}
      <header className="sticky top-0 z-40 w-full border-b border-border bg-background lg:hidden">
        <div className="mx-auto flex h-14 items-center justify-between px-4">
          <Link href="/" onClick={() => setMobileOpen(false)} className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center border border-foreground bg-foreground">
              <span className="text-sm font-semibold text-background" style={{ fontFamily: SERIF }}>智</span>
            </div>
            <span className="text-lg font-semibold tracking-tight" style={{ fontFamily: SERIF }}>智投</span>
            <span className="text-xs font-medium tracking-wide text-muted-foreground">V4</span>
          </Link>

          <button
            onClick={() => setMobileOpen(!mobileOpen)}
            className="inline-flex h-11 w-11 items-center justify-center text-muted-foreground transition-colors hover:text-foreground"
            aria-label="切换导航"
            aria-expanded={mobileOpen}
          >
            {mobileOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
          </button>
        </div>

        {mobileOpen && (
          <nav className="max-h-[calc(100dvh-3.5rem)] space-y-5 overflow-y-auto border-t border-border px-4 py-4">
            {renderNavGroups("mobile")}
          </nav>
        )}
      </header>
    </>
  );
}
