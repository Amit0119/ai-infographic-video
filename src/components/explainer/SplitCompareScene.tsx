import React from "react";
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import type { SplitCompareSceneProps, SplitCompareSide } from "../../types";
import { ExplainerIcon } from "./ExplainerIcon";
import { ExplainerMascot } from "./ExplainerMascot";

export const SplitCompareScene: React.FC<SplitCompareSceneProps> = ({
  headline,
  left,
  right,
  style,
}) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();

  const surface = style.surfaceColor || "#FFFFFF";
  const primary = style.primaryColor || "#2563EB";
  const secondary = style.secondaryColor || "#0EA5E9";
  const accentDefault = style.accentColor || "#10B981";
  const textColor = style.textColor || "#0F172A";
  const subtextColor = style.subtextColor || "#475569";
  const fontFamily = style.fontFamily || "Inter, sans-serif";

  // Staggered entrances
  const headSpring = spring({ frame, fps, config: { damping: 14, stiffness: 120 } });
  const leftSpring = spring({ frame: Math.max(0, frame - 10), fps, config: { damping: 13, stiffness: 105 } });
  const vsSpring = spring({ frame: Math.max(0, frame - 24), fps, config: { damping: 12, stiffness: 150 } });
  const rightSpring = spring({ frame: Math.max(0, frame - 32), fps, config: { damping: 13, stiffness: 105 } });

  // Voiceover-paced spotlight shift: Left focus -> Right focus -> Both bright at wrap-up
  const safeDur = Math.max(90, durationInFrames);
  const shiftToRightFrame = Math.round(safeDur * 0.48);
  const wrapUpFrame = Math.round(safeDur * 0.86);

  const shiftToRight = spring({
    frame: Math.max(0, frame - shiftToRightFrame),
    fps,
    config: { damping: 16, stiffness: 90 },
  });
  const wrapUp = spring({
    frame: Math.max(0, frame - wrapUpFrame),
    fps,
    config: { damping: 16, stiffness: 90 },
  });

  // Active weight (0 = dim/secondary, 1 = spotlighted)
  const leftFocus = Math.min(1, 1 - shiftToRight * 0.85 + wrapUp * 0.85);
  const rightFocus = Math.min(1, 0.15 + shiftToRight * 0.85);

  // Subtle VS badge pulse right when focus switches
  const vsPulse = 1 + Math.sin(shiftToRight * Math.PI) * 0.14;

  const renderCard = (
    side: SplitCompareSide,
    enterAnim: number,
    direction: -1 | 1,
    fallbackAccent: string,
    statDelay: number,
    focusWeight: number
  ) => {
    const accent = side.accent || fallbackAccent;
    const statPop = spring({
      frame: Math.max(0, frame - statDelay),
      fps,
      config: { damping: 11, stiffness: 140 },
    });

    const cardOpacity = enterAnim * interpolate(focusWeight, [0, 1], [0.72, 1]);
    const focusScale = interpolate(focusWeight, [0, 1], [0.97, 1.025]);
    const enterScale = interpolate(enterAnim, [0, 1], [0.92, 1]);
    const iconFloat = Math.sin(frame / 14 + (direction === -1 ? 0 : Math.PI)) * (3 + focusWeight * 4);
    const borderAlpha = focusWeight > 0.6 ? "55" : "18";

    return (
      <div
        style={{
          flex: 1,
          maxWidth: 720,
          backgroundColor: surface,
          borderRadius: 32,
          padding: "46px 48px 50px",
          position: "relative",
          overflow: "hidden",
          boxShadow:
            focusWeight > 0.6
              ? `0 28px 64px ${accent}26, 0 8px 22px rgba(15, 23, 42, 0.08)`
              : "0 16px 40px rgba(15, 23, 42, 0.05), 0 4px 12px rgba(15, 23, 42, 0.03)",
          border: `2px solid ${accent}${borderAlpha}`,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          textAlign: "center",
          transform: `translateX(${interpolate(enterAnim, [0, 1], [direction * 60, 0])}px) scale(${
            enterScale * focusScale
          })`,
          opacity: cardOpacity,
        }}
      >
        {/* Colored Top Accent Bar */}
        <div
          style={{
            position: "absolute",
            top: 0,
            left: 0,
            right: 0,
            height: 10,
            backgroundColor: accent,
            opacity: interpolate(focusWeight, [0, 1], [0.45, 1]),
          }}
        />

        {/* Soft Tinted Floating Icon Circle */}
        <div
          style={{
            width: 108,
            height: 108,
            borderRadius: 28,
            backgroundColor: `${accent}16`,
            border: `2px solid ${accent}30`,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            marginBottom: 24,
            transform: `translateY(${iconFloat}px) scale(${interpolate(focusWeight, [0, 1], [0.95, 1.05])})`,
          }}
        >
          <ExplainerIcon name={side.icon} size={54} color={accent} strokeWidth={2.2} />
        </div>

        {/* Label Pill */}
        <div
          style={{
            padding: "6px 20px",
            borderRadius: 999,
            backgroundColor: `${accent}14`,
            fontSize: 23,
            fontWeight: 800,
            color: textColor,
            textTransform: "uppercase",
            letterSpacing: "0.08em",
            marginBottom: 18,
          }}
        >
          {side.label}
        </div>

        {/* Big Bold Stat */}
        <div
          style={{
            fontSize: 60,
            fontWeight: 900,
            lineHeight: 1.08,
            letterSpacing: "-0.03em",
            color: accent,
            marginBottom: 18,
            transform: `scale(${interpolate(statPop, [0, 1], [0.82, 1])})`,
            opacity: statPop,
          }}
        >
          {side.stat}
        </div>

        {/* Concise Subtext */}
        <p
          style={{
            margin: 0,
            fontSize: 28,
            fontWeight: 500,
            lineHeight: 1.38,
            color: subtextColor,
            maxWidth: 540,
          }}
        >
          {side.subtext}
        </p>
      </div>
    );
  };

  return (
    <AbsoluteFill
      style={{
        display: "flex",
        flexDirection: "column",
        justifyContent: "flex-start",
        alignItems: "center",
        padding: "78px 96px 180px",
        fontFamily,
        overflow: "hidden",
      }}
    >
      {/* Scene Headline */}
      <h2
        style={{
          margin: "0 0 48px 0",
          fontSize: 58,
          fontWeight: 800,
          letterSpacing: "-0.03em",
          color: textColor,
          textAlign: "center",
          transform: `translateY(${interpolate(headSpring, [0, 1], [28, 0])}px)`,
          opacity: headSpring,
        }}
      >
        {headline}
      </h2>

      {/* Side-by-Side Comparison Row */}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          width: "100%",
          gap: 36,
          position: "relative",
        }}
      >
        {renderCard(left, leftSpring, -1, primary, 22, leftFocus)}

        {/* Center VS Badge */}
        <div
          style={{
            width: 82,
            height: 82,
            borderRadius: "50%",
            backgroundColor: textColor,
            color: "#FFFFFF",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            fontSize: 26,
            fontWeight: 900,
            letterSpacing: "0.06em",
            flexShrink: 0,
            boxShadow: "0 14px 32px rgba(15, 23, 42, 0.22)",
            transform: `scale(${vsSpring * vsPulse})`,
            opacity: vsSpring,
          }}
        >
          VS
        </div>

        {renderCard(right, rightSpring, 1, accentDefault, 44, rightFocus)}
      </div>

      {/* Friendly 2D Mascot Comparing Both Tracks (Bottom-Center) */}
      <div
        style={{
          position: "absolute",
          bottom: 18,
          left: "50%",
          transform: "translateX(-50%)",
          display: "flex",
          alignItems: "flex-end",
          justifyContent: "center",
        }}
      >
        <ExplainerMascot
          pose="compare"
          primaryColor={primary}
          secondaryColor={secondary}
          accentColor={accentDefault}
          size={180}
        />
      </div>
    </AbsoluteFill>
  );
};