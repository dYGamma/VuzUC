FUNCTION_BLOCK FB_VFD
(* Variable frequency drive: run command (DO), frequency reference (AO), fault contact (DI). *)
VAR_INPUT
  CmdStart : BOOL;              (* start request, rising edge *)
  CmdStop : BOOL;               (* stop request, level *)
  CmdReset : BOOL;              (* alarm reset, level *)
  SpeedSp : REAL;               (* frequency setpoint, Hz *)
  Fault : BOOL;                 (* TRUE = drive fault *)
  FreqMin : REAL := 0.0;        (* frequency at RawLo, Hz *)
  FreqMax : REAL := 50.0;       (* frequency at RawHi, Hz *)
  RawLo : INT := 0;
  RawHi : INT := 27648;
END_VAR
VAR_OUTPUT
  QRun : BOOL;
  SpeedRaw : INT;
  Running : BOOL;
  Alarm : BOOL;
END_VAR
VAR
  rStart : R_TRIG;
  f : REAL;
END_VAR
  rStart(CLK := CmdStart);
  IF Fault THEN
    Alarm := TRUE;
  ELSIF CmdReset THEN
    Alarm := FALSE;
  END_IF;
  IF CmdStop OR Alarm THEN
    Running := FALSE;
  ELSIF rStart.Q THEN
    Running := TRUE;
  END_IF;
  QRun := Running;
  f := LIMIT(FreqMin, SpeedSp, FreqMax);
  IF Running AND (FreqMax > FreqMin) THEN
    SpeedRaw := REAL_TO_INT(INT_TO_REAL(RawLo) + (f - FreqMin) / (FreqMax - FreqMin) * (INT_TO_REAL(RawHi) - INT_TO_REAL(RawLo)));
  ELSE
    SpeedRaw := RawLo;
  END_IF;
END_FUNCTION_BLOCK
