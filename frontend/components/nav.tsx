"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { motion } from "framer-motion";
import { BarChart3, PieChart, FileText, Home, Scale, Menu, X, Sparkles, History } from "lucide-react";
import { useState } from "react";

const SERIF = "'Noto Serif CJK SC', 'Noto Serif SC', 'Songti SC', 'STSong', 'SimSun', serif";

const navItems = [
  { href: "/", label: "首页", icon: Home },
  { href: "/fund", label: "基金分析", icon: BarChart3 },
  { href: "/portfolio", label: "我的组合", icon: PieChart },
  { href: "/insights", label: "组合洞察", icon: Sparkles },
  { href: "/compare", label: "基金对比", icon: Scale },
  { href: "/backtest", label: "诚实回测", icon: History },
  { href: "/review", label: "投资复盘", icon: FileText },
  { href: "/history-frequency", label: "历史频率", icon: History },
];

export function Nav() {
  const pathname = usePathname();
  const [mobileOpen, setMobileOpen] = useState(false);

  const isActive = (href: string) => {
    if (href === "/") return pathname === "/";
    return pathname === href || pathname.startsWith(`${href}/`);
  };

  return (
    <>
      {/* Desktop sidebar */}
      <aside className="fixed left-0 top-0 z-40 hidden h-full w-56 flex-col border-r border-border bg-background lg:flex">
        <div className="flex h-20 items-center border-b-2 border-foreground px-5">
          <Link href="/" className="flex items-center gap-3">
            <div className="flex h-8 w-8 items-center justify-center border border-foreground bg-foreground">
              <span className="text-sm font-semibold text-background" style={{ fontFamily: SERIF }}>智</span>
            </div>
            <span className="text-xl font-semibold tracking-tight" style={{ fontFamily: SERIF }}>智投</span>
          </Link>
        </div>

        <nav className="flex flex-1 flex-col px-5 py-3">
          {navItems.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              className={`relative flex items-center gap-3 border-b border-border/70 py-3.5 text-sm transition-colors ${
                isActive(item.href)
                  ? "font-semibold text-foreground"
                  : "font-normal text-muted-foreground hover:text-foreground"
              }`}
            >
              <item.icon className="h-4 w-4" strokeWidth={isActive(item.href) ? 2 : 1.5} />
              {item.label}
              {isActive(item.href) && (
                <motion.div
                  layoutId="activeSidebarNav"
                  className="absolute inset-x-0 bottom-[-1px] h-0.5 bg-foreground"
                  transition={{ type: "spring", bounce: 0.2, duration: 0.6 }}
                />
              )}
            </Link>
          ))}
        </nav>

        <div className="border-t-2 border-foreground px-5 py-5">
          <div className="text-xs font-semibold tracking-wide" style={{ fontFamily: SERIF }}>Fund Analyzer</div>
          <div className="mt-2 text-xs leading-relaxed text-muted-foreground">
            数据来自 akshare 公开接口，仅供参考。
          </div>
        </div>
      </aside>

      {/* Mobile header */}
      <header className="sticky top-0 z-40 w-full border-b border-border bg-background lg:hidden">
        <div className="mx-auto flex h-14 items-center justify-between px-4">
          <Link href="/" className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center border border-foreground bg-foreground">
              <span className="text-sm font-semibold text-background" style={{ fontFamily: SERIF }}>智</span>
            </div>
            <span className="text-lg font-semibold tracking-tight" style={{ fontFamily: SERIF }}>智投</span>
          </Link>

          <button
            onClick={() => setMobileOpen(!mobileOpen)}
            className="inline-flex h-9 w-9 items-center justify-center text-muted-foreground transition-colors hover:text-foreground"
            aria-label="切换导航"
          >
            {mobileOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
          </button>
        </div>

        {mobileOpen && (
          <nav className="border-t border-border px-4">
            {navItems.map((item) => (
              <Link
                key={item.href}
                href={item.href}
                onClick={() => setMobileOpen(false)}
                className={`flex items-center gap-3 border-b border-border/70 py-3 text-sm last:border-b-0 ${
                  isActive(item.href)
                    ? "font-semibold text-foreground"
                    : "font-normal text-muted-foreground hover:text-foreground"
                }`}
              >
                <item.icon className="h-4 w-4" strokeWidth={isActive(item.href) ? 2 : 1.5} />
                {item.label}
              </Link>
            ))}
          </nav>
        )}
      </header>
    </>
  );
}
