FUNCTION_BLOCK FB_MotorReversing
(* Reversing starter: forward and reverse contactors -> thermal relay -> motor.
   State: 0 = Stop, 1 = Starting forward, 2 = Running forward, 3 = Starting reverse,
          4 = Running reverse, 5 = Pause before direction change, 6 = Alarm.
   AlarmCode: 1 = no feedback within FbTime, 2 = feedback lost, 3 = overload,
              4 = both contactors closed or a contactor not released before a direction change.
   A contactor is never energized while the other one is still closed (program interlock). *)
VAR_INPUT
  CmdFwd : BOOL;                (* start forward, rising edge *)
  CmdRev : BOOL;                (* start reverse, rising edge *)
  CmdStop : BOOL;               (* stop request, level *)
  CmdReset : BOOL;              (* alarm reset, level *)
  FbFwd : BOOL;                 (* TRUE = forward contactor closed *)
  FbRev : BOOL;                 (* TRUE = reverse contactor closed *)
  Overload : BOOL;              (* TRUE = thermal relay tripped *)
  FbTime : TIME := T#2000ms;    (* time to confirm the start *)
  PauseTime : TIME := T#500ms;  (* pause before a direction change *)
END_VAR
VAR_OUTPUT
  QFwd : BOOL;
  QRev : BOOL;
  Running : BOOL;
  Direction : INT;              (* 1 = forward, -1 = reverse, 0 = none *)
  Alarm : BOOL;
  AlarmCode : INT;
  State : INT;
END_VAR
VAR
  rFwd : R_TRIG;
  rRev : R_TRIG;
  tFb : TON;
  tPause : TON;
  tRelease : TON;
  NextDir : INT;
END_VAR
  rFwd(CLK := CmdFwd);
  rRev(CLK := CmdRev);
  tFb(IN := (State = 1) OR (State = 3), PT := FbTime);
  tPause(IN := State = 5, PT := PauseTime);
  tRelease(IN := (State = 5) AND (FbFwd OR FbRev), PT := FbTime);
  IF FbFwd AND FbRev AND (State <> 6) THEN
    State := 6;
    AlarmCode := 4;
  END_IF;
  CASE State OF
    0:
      IF NOT CmdStop AND NOT Overload THEN
        IF rFwd.Q THEN
          State := 1;
        ELSIF rRev.Q THEN
          State := 3;
        END_IF;
      END_IF;
    1, 2, 3, 4:
      IF Overload THEN
        State := 6;
        AlarmCode := 3;
      ELSIF CmdStop THEN
        State := 0;
      ELSIF ((State = 1) OR (State = 2)) AND rRev.Q THEN
        NextDir := -1;
        State := 5;
      ELSIF ((State = 3) OR (State = 4)) AND rFwd.Q THEN
        NextDir := 1;
        State := 5;
      ELSIF (State = 1) AND FbFwd THEN
        State := 2;
      ELSIF (State = 3) AND FbRev THEN
        State := 4;
      ELSIF ((State = 2) AND NOT FbFwd) OR ((State = 4) AND NOT FbRev) THEN
        State := 6;
        AlarmCode := 2;
      ELSIF tFb.Q THEN
        State := 6;
        AlarmCode := 1;
      END_IF;
    5:
      IF Overload THEN
        State := 6;
        AlarmCode := 3;
      ELSIF CmdStop THEN
        State := 0;
      ELSIF tRelease.Q THEN
        State := 6;
        AlarmCode := 4;
      ELSIF tPause.Q AND NOT FbFwd AND NOT FbRev THEN
        IF NextDir > 0 THEN
          State := 1;
        ELSE
          State := 3;
        END_IF;
      END_IF;
    6:
      IF CmdReset AND NOT Overload AND NOT (FbFwd AND FbRev) THEN
        State := 0;
        AlarmCode := 0;
      END_IF;
  END_CASE;
  QFwd := ((State = 1) OR (State = 2)) AND NOT FbRev;
  QRev := ((State = 3) OR (State = 4)) AND NOT FbFwd;
  Running := (State = 2) OR (State = 4);
  IF (State = 1) OR (State = 2) THEN
    Direction := 1;
  ELSIF (State = 3) OR (State = 4) THEN
    Direction := -1;
  ELSE
    Direction := 0;
  END_IF;
  Alarm := State = 6;
END_FUNCTION_BLOCK
