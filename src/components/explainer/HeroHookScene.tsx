import React from "react";
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import type { HeroHookSceneProps } from "../../types";
import { ExplainerIcon } from "./ExplainerIcon";
import { ExplainerMascot } from "./ExplainerMascot";

export const HeroHookScene: React.FC<HeroHookSceneProps> = ({
  badge = "POLICY UPDATE",
  headline,
  tagline,
  icon = "calendar-check",
  style,
}) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();

  const primary = style.primaryColor || "#2563EB";
  const secondary = style.secondaryColor || "#0EA5E9";
  const accent = style.accentColor || "#10B981";
  const surface = style.surfaceColor || "#FFFFFF";
  const textColor = style.textColor || "#0F172A";
  const subtextColor = style.subtextColor || "#475569";
  const fontFamily = style.fontFamily || "Inter, sans-serif";

  // Staggered entrances
  const iconSpring = spring({ frame, fps, config: { damping: 12, stiffness: 120 } });
  const badgeSpring = spring({ frame: Math.max(0, frame - 8), fps, config: { damping: 14, stiffness: 140 } });
  const titleSpring = spring({ frame: Math.max(0, frame - 15), fps, config: { damping: 14, stiffness: 110 } });
  const barSpring = spring({ frame: Math.max(0, frame - 24), fps, config: { damping: 16, stiffness: 100 } });
  const taglineSpring = spring({ frame: Math.max(0, frame - 32), fps, config: { damping: 14, stiffness: 105 } });
  const bubbleSpring = spring({ frame: Math.max(0, frame - 42), fps, config: { damping: 12, stiffness: 130 } });

  // Continuous living motion across the whole scene
  const floatY = Math.sin(frame / 16) * 8;
  const iconRotate = Math.sin(frame / 28) * 3;
  const pulseCycle = (frame % 70) / 70;
  const ringScale = interpolate(pulseCycle, [0, 1], [1, 1.52]);
  const ringOpacity = interpolate(pulseCycle, [0, 0.2, 1], [0, 0.34, 0]);

  // Mid-scene gentle emphasis on tagline synced with voiceover progress
  const midPoint = Math.round(durationInFrames * 0.45);
  const taglineHighlight = spring({
    frame: Math.max(0, frame - midPoint),
    fps,
    config: { damping: 14, stiffness: 100 },
  });
  const taglineScale = interpolate(taglineHighlight, [0, 0.5, 1], [1, 1.03, 1.01]);

  // Shimmer sweep across accent bar
  const shimmerX = interpolate(frame % 90, [0, 90], [-160, 260]);

  return (
    <AbsoluteFill
      style={{
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        padding: "70px 160px 100px",
        fontFamily,
        textAlign: "center",
        overflow: "hidden",
      }}
    >
      {/* Floating Decorative Ambient Shapes */}
      <div
        style={{
          position: "absolute",
          top: 120 + Math.sin(frame / 20) * 14,
          left: 130 + Math.cos(frame / 25) * 10,
          width: 44,
          height: 44,
          borderRadius: 14,
          border: `4px solid ${primary}28`,
          transform: `rotate(${18 + frame * 0.4}deg)`,
        }}
      />
      <div
        style={{
          position: "absolute",
          bottom: 160 + Math.cos(frame / 18) * 14,
          left: 190,
          width: 24,
          height: 24,
          borderRadius: "50%",
          backgroundColor: `${accent}35`,
        }}
      />
      <div
        style={{
          position: "absolute",
          top: 170 + Math.cos(frame / 22) * 12,
          right: 220,
          width: 30,
          height: 30,
          borderRadius: "50%",
          border: `4px solid ${secondary}33`,
        }}
      />

      {/* Animated Icon Medallion */}
      <div
        style={{
          position: "relative",
          marginBottom: 38,
          transform: `translateY(${floatY}px) rotate(${iconRotate}deg) scale(${iconSpring})`,
          opacity: iconSpring,
        }}
      >
        <div
          style={{
            position: "absolute",
            inset: -14,
            borderRadius: 44,
            border: `3px solid ${primary}`,
            transform: `scale(${ringScale})`,
            opacity: ringOpacity,
          }}
        />
        <div
          style={{
            width: 140,
            height: 140,
            borderRadius: 36,
            background: `linear-gradient(135deg, ${primary}, ${secondary})`,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            boxShadow: `0 24px 54px ${primary}38`,
          }}
        >
          <ExplainerIcon name={icon} size={70} color="#FFFFFF" strokeWidth={2.2} />
        </div>
      </div>

      {/* Uppercase Pill Badge */}
      {badge && (
        <div
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: 10,
            padding: "10px 26px",
            borderRadius: 999,
            backgroundColor: `${primary}16`,
            border: `1.5px solid ${primary}33`,
            color: primary,
            fontSize: 22,
            fontWeight: 800,
            letterSpacing: "0.14em",
            textTransform: "uppercase",
            marginBottom: 26,
            transform: `translateY(${interpolate(badgeSpring, [0, 1], [20, 0])}px)`,
            opacity: badgeSpring,
          }}
        >
          <span
            style={{
              width: 10,
              height: 10,
              borderRadius: "50%",
              backgroundColor: accent,
              display: "inline-block",
              transform: `scale(${0.85 + Math.sin(frame / 8) * 0.25})`,
            }}
          />
          {badge}
        </div>
      )}

      {/* Bold Headline */}
      <h1
        style={{
          margin: 0,
          maxWidth: 1320,
          fontSize: 84,
          fontWeight: 900,
          lineHeight: 1.08,
          letterSpacing: "-0.035em",
          color: textColor,
          transform: `translateY(${interpolate(titleSpring, [0, 1], [36, 0])}px)`,
          opacity: titleSpring,
        }}
      >
        {headline}
      </h1>

      {/* Shimmering Accent Bar */}
      <div
        style={{
          position: "relative",
          width: interpolate(barSpring, [0, 1], [0, 160]),
          height: 8,
          borderRadius: 999,
          background: `linear-gradient(90deg, ${primary}, ${secondary})`,
          marginTop: 30,
          marginBottom: 30,
          opacity: barSpring,
          overflow: "hidden",
        }}
      >
        <div
          style={{
            position: "absolute",
            top: 0,
            bottom: 0,
            width: 60,
            background: "linear-gradient(90deg, transparent, rgba(255,255,255,0.75), transparent)",
            transform: `translateX(${shimmerX}px)`,
          }}
        />
      </div>

      {/* Tagline Pill Card */}
      {tagline && (
        <div
          style={{
            maxWidth: 1020,
            padding: "18px 36px",
            borderRadius: 22,
            backgroundColor: `${surface}E8`,
            border: `1.5px solid ${primary}22`,
            boxShadow: "0 14px 36px rgba(15, 23, 42, 0.06)",
            transform: `translateY(${interpolate(taglineSpring, [0, 1], [24, 0])}px) scale(${taglineScale})`,
            opacity: taglineSpring,
          }}
        >
          <p
            style={{
              margin: 0,
              fontSize: 36,
              fontWeight: 600,
              lineHeight: 1.35,
              color: subtextColor,
            }}
          >
            {tagline}
          </p>
        </div>
      )}

      {/* Friendly Waving 2D Cartoon Mascot (Bottom-Right) */}
      <div
        style={{
          position: "absolute",
          bottom: 34,
          right: 68,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
        }}
      >
        <div
          style={{
            marginBottom: 6,
            padding: "8px 18px",
            borderRadius: 18,
            backgroundColor: surface,
            border: `1.5px solid ${primary}30`,
            boxShadow: "0 10px 24px rgba(15, 23, 42, 0.09)",
            color: primary,
            fontSize: 20,
            fontWeight: 800,
            transform: `translateY(${interpolate(bubbleSpring, [0, 1], [14, 0])}px) scale(${bubbleSpring})`,
            opacity: bubbleSpring,
          }}
        >
          Hi Team!
        </div>
        <ExplainerMascot
          pose="wave"
          primaryColor={primary}
          secondaryColor={secondary}
          accentColor={accent}
          size={215}
        />
      </div>
    </AbsoluteFill>
  );
};