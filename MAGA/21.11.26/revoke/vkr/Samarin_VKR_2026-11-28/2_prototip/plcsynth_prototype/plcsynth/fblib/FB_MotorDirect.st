FUNCTION_BLOCK FB_MotorDirect
(* Direct-on-line motor starter: relay -> contactor -> thermal relay -> motor.
   State: 0 = Stop, 1 = Starting, 2 = Running, 3 = Alarm.
   AlarmCode: 1 = no feedback within FbTime, 2 = feedback lost, 3 = overload. *)
VAR_INPUT
  CmdStart : BOOL;              (* start request, rising edge *)
  CmdStop : BOOL;               (* stop request, level *)
  CmdReset : BOOL;              (* alarm reset, level *)
  RunFb : BOOL;                 (* TRUE = contactor closed *)
  Overload : BOOL;              (* TRUE = thermal relay tripped *)
  FbTime : TIME := T#2000ms;    (* time to confirm the start *)
END_VAR
VAR_OUTPUT
  QRun : BOOL;                  (* contactor coil command *)
  Running : BOOL;
  Alarm : BOOL;
  AlarmCode : INT;
  State : INT;
END_VAR
VAR
  tFb : TON;
  rStart : R_TRIG;
END_VAR
  rStart(CLK := CmdStart);
  tFb(IN := State = 1, PT := FbTime);
  CASE State OF
    0:
      IF rStart.Q AND NOT CmdStop AND NOT Overload THEN
        State := 1;
      END_IF;
    1:
      IF Overload THEN
        State := 3;
        AlarmCode := 3;
      ELSIF CmdStop THEN
        State := 0;
      ELSIF RunFb THEN
        State := 2;
      ELSIF tFb.Q THEN
        State := 3;
        AlarmCode := 1;
      END_IF;
    2:
      IF Overload THEN
        State := 3;
        AlarmCode := 3;
      ELSIF CmdStop THEN
        State := 0;
      ELSIF NOT RunFb THEN
        State := 3;
        AlarmCode := 2;
      END_IF;
    3:
      IF CmdReset AND NOT Overload THEN
        State := 0;
        AlarmCode := 0;
      END_IF;
  END_CASE;
  QRun := (State = 1) OR (State = 2);
  Running := State = 2;
  Alarm := State = 3;
END_FUNCTION_BLOCK
