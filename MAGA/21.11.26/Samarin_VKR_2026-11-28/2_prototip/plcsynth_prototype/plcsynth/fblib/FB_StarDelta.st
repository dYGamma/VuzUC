FUNCTION_BLOCK FB_StarDelta
(* Star-delta starter: line, star and delta contactors, thermal relay, motor.
   State: 0 = Stop, 1 = Star, 2 = Switch pause, 3 = Delta starting, 4 = Running (delta), 5 = Alarm.
   AlarmCode: 1 = no feedback within FbTime, 2 = feedback lost, 3 = overload,
              4 = star and delta contactors closed together or star contactor not released.
   The delta contactor is never energized while the star contactor is closed (program interlock). *)
VAR_INPUT
  CmdStart : BOOL;              (* start request, rising edge *)
  CmdStop : BOOL;               (* stop request, level *)
  CmdReset : BOOL;              (* alarm reset, level *)
  FbLine : BOOL;                (* TRUE = line contactor closed *)
  FbStar : BOOL;                (* TRUE = star contactor closed *)
  FbDelta : BOOL;               (* TRUE = delta contactor closed *)
  Overload : BOOL;              (* TRUE = thermal relay tripped *)
  StarTime : TIME := T#5000ms;  (* run time in star *)
  SwitchPause : TIME := T#50ms; (* pause between star and delta *)
  FbTime : TIME := T#1000ms;    (* time to confirm each switching *)
END_VAR
VAR_OUTPUT
  QLine : BOOL;
  QStar : BOOL;
  QDelta : BOOL;
  Running : BOOL;
  Alarm : BOOL;
  AlarmCode : INT;
  State : INT;
END_VAR
VAR
  rStart : R_TRIG;
  tStar : TON;
  tPause : TON;
  tFbStar : TON;
  tRelease : TON;
  tFbDelta : TON;
END_VAR
  rStart(CLK := CmdStart);
  tStar(IN := State = 1, PT := StarTime);
  tPause(IN := (State = 2) AND NOT FbStar, PT := SwitchPause);
  tFbStar(IN := (State = 1) AND NOT (FbLine AND FbStar), PT := FbTime);
  tRelease(IN := (State = 2) AND FbStar, PT := FbTime);
  tFbDelta(IN := State = 3, PT := FbTime);
  IF FbStar AND FbDelta AND (State <> 5) THEN
    State := 5;
    AlarmCode := 4;
  END_IF;
  IF Overload AND (State >= 1) AND (State <= 4) THEN
    State := 5;
    AlarmCode := 3;
  ELSIF CmdStop AND (State >= 1) AND (State <= 4) THEN
    State := 0;
  END_IF;
  CASE State OF
    0:
      IF rStart.Q AND NOT CmdStop AND NOT Overload THEN
        State := 1;
      END_IF;
    1:
      IF tFbStar.Q THEN
        State := 5;
        AlarmCode := 1;
      ELSIF tStar.Q AND FbLine AND FbStar THEN
        State := 2;
      END_IF;
    2:
      IF NOT FbLine THEN
        State := 5;
        AlarmCode := 2;
      ELSIF tRelease.Q THEN
        State := 5;
        AlarmCode := 4;
      ELSIF tPause.Q THEN
        State := 3;
      END_IF;
    3:
      IF FbLine AND FbDelta THEN
        State := 4;
      ELSIF tFbDelta.Q THEN
        State := 5;
        AlarmCode := 1;
      END_IF;
    4:
      IF NOT (FbLine AND FbDelta) THEN
        State := 5;
        AlarmCode := 2;
      END_IF;
    5:
      IF CmdReset AND NOT Overload AND NOT (FbStar AND FbDelta) THEN
        State := 0;
        AlarmCode := 0;
      END_IF;
  END_CASE;
  QLine := (State >= 1) AND (State <= 4);
  QStar := (State = 1) AND NOT FbDelta;
  QDelta := ((State = 3) OR (State = 4)) AND NOT FbStar;
  Running := State = 4;
  Alarm := State = 5;
END_FUNCTION_BLOCK
