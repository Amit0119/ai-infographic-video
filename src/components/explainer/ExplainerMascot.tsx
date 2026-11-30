import React from "react";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";

export type MascotPose = "wave" | "compare" | "laptop" | "thumbs_up";

interface ExplainerMascotProps {
  pose: MascotPose;
  primaryColor?: string;
  secondaryColor?: string;
  accentColor?: string;
  size?: number;
}

export const ExplainerMascot: React.FC<ExplainerMascotProps> = ({
  pose,
  primaryColor = "#2563EB",
  secondaryColor = "#0EA5E9",
  accentColor = "#10B981",
  size = 220,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const enter = spring({
    frame,
    fps,
    config: { damping: 12, stiffness: 115 },
  });

  const bobY = Math.sin(frame / 14) * 5;
  const headTilt = Math.sin(frame / 22) * 2.5;
  const blinkPhase = frame % 90;
  const eyeScaleY = blinkPhase >= 84 && blinkPhase <= 88 ? 0.12 : 1;

  const waveAngle =
    pose === "wave"
      ? -38 + Math.sin(frame / 5) * 18
      : pose === "thumbs_up"
      ? -32 + Math.sin(frame / 12) * 5
      : pose === "compare"
      ? -14 + Math.sin(frame / 10) * 8
      : 6 + Math.sin(frame / 6) * 4;

  const leftArmAngle =
    pose === "compare"
      ? 16 - Math.sin(frame / 10) * 8
      : pose === "laptop"
      ? -8 - Math.sin(frame / 6) * 4
      : 4;

  const badgeFill = pose === "thumbs_up" ? accentColor : primaryColor;

  return (
    <div
      style={{
        width: size,
        height: Math.round(size * 1.08),
        transform: `translateY(${interpolate(enter, [0, 1], [32, 0]) + bobY}px) scale(${interpolate(
          enter,
          [0, 1],
          [0.85, 1]
        )})`,
        opacity: enter,
        filter: "drop-shadow(0 16px 28px rgba(15, 23, 42, 0.14))",
        pointerEvents: "none",
      }}
    >
      <svg width="100%" height="100%" viewBox="0 0 220 238" fill="none">
        {/* Soft Ground Shadow */}
        <ellipse cx="110" cy="224" rx="64" ry="10" fill="rgba(15, 23, 42, 0.12)" />

        {/* Torso / Smart Casual Hoodie */}
        <path
          d="M62 146 C62 124, 158 124, 158 146 L166 206 C166 214, 158 218, 150 218 L70 218 C62 218, 54 214, 54 206 Z"
          fill={badgeFill}
        />
        {/* Inner Shirt Collar */}
        <path d="M94 128 L110 148 L126 128 Z" fill="#FFFFFF" />
        {/* Chest Accent Stripe */}
        <rect x="74" y="166" width="72" height="10" rx="5" fill={secondaryColor} opacity="0.45" />

        {/* Left Arm */}
        <g transform={`rotate(${leftArmAngle} 64 142)`}>
          <rect x="42" y="136" width="24" height="58" rx="12" fill={badgeFill} />
          <circle cx="54" cy="196" r="11" fill="#FDBA74" />
        </g>

        {/* Right Arm (Animated per Pose) */}
        <g transform={`rotate(${waveAngle} 156 142)`}>
          <rect x="154" y="136" width="24" height="58" rx="12" fill={badgeFill} />
          <circle cx="166" cy="196" r="11" fill="#FDBA74" />
          {pose === "thumbs_up" && (
            <rect x="161" y="176" width="9" height="16" rx="4.5" fill="#FDBA74" />
          )}
        </g>

        {/* Neck */}
        <rect x="99" y="108" width="22" height="22" rx="8" fill="#FDBA74" />

        {/* Head Group */}
        <g transform={`rotate(${headTilt} 110 74)`}>
          {/* Ears */}
          <circle cx="66" cy="76" r="10" fill="#FDBA74" />
          <circle cx="154" cy="76" r="10" fill="#FDBA74" />

          {/* Face */}
          <rect x="68" y="32" width="84" height="82" rx="38" fill="#FED7AA" />

          {/* Stylish Hair */}
          <path
            d="M66 64 C64 30, 92 18, 116 20 C140 22, 156 36, 154 62 C146 46, 132 42, 114 44 C94 46, 76 50, 66 64 Z"
            fill="#1E293B"
          />

          {/* Eyebrows */}
          <path d="M84 58 Q92 54 100 58" stroke="#1E293B" strokeWidth="3.5" strokeLinecap="round" />
          <path d="M120 58 Q128 54 136 58" stroke="#1E293B" strokeWidth="3.5" strokeLinecap="round" />

          {/* Blinking Eyes */}
          <g transform={`translate(0, 72) scale(1, ${eyeScaleY}) translate(0, -72)`}>
            <circle cx="92" cy="72" r="6.5" fill="#0F172A" />
            <circle cx="128" cy="72" r="6.5" fill="#0F172A" />
            <circle cx="94" cy="70" r="2.2" fill="#FFFFFF" />
            <circle cx="130" cy="70" r="2.2" fill="#FFFFFF" />
          </g>

          {/* Warm Cheek Blush */}
          <ellipse cx="82" cy="84" rx="7" ry="4" fill="#FB7185" opacity="0.35" />
          <ellipse cx="138" cy="84" rx="7" ry="4" fill="#FB7185" opacity="0.35" />

          {/* Friendly Smile */}
          <path
            d="M96 90 Q110 103 124 90"
            stroke="#0F172A"
            strokeWidth="4"
            strokeLinecap="round"
            fill="none"
          />
        </g>

        {/* Optional Laptop Prop for 'laptop' Pose */}
        {pose === "laptop" && (
          <g transform="translate(46, 162)">
            <rect
              x="8"
              y="0"
              width="112"
              height="62"
              rx="10"
              fill="#1E293B"
              stroke="#FFFFFF"
              strokeWidth="2.5"
            />
            <circle cx="64" cy="31" r="10" fill={secondaryColor} />
            <rect x="0" y="60" width="128" height="8" rx="4" fill="#64748B" />
          </g>
        )}
      </svg>
    </div>
  );
};