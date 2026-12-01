VAR
  LevelHigh : REAL := 1.6;   (* start pumping, m *)
  LevelLow : REAL := 0.4;    (* stop pumping, m *)
  DutyPump : INT := 1;       (* 1 = M1 is duty, 2 = M2 is duty *)
  NeedPump : BOOL;
  LevelAlarm : BOOL;         (* level transmitter fault *)
  BackupRun : TP;            (* backup pumping pulse in sensor fault mode *)
END_VAR
(* Drainage sump: pump down between LevelHigh and LevelLow by the level transmitter LT1.
   LT1 fault -> alarm and backup mode: the high-level float switch LSH1 starts
   a pumping pulse of fixed duration.
   Duty pump alarm -> the standby pump takes over. *)
LevelAlarm := LT1.Fault;
BackupRun(IN := LT1.Fault AND LSH1.Q, PT := T#120s);
IF LT1.Fault THEN
  NeedPump := BackupRun.Q;
ELSIF LT1.Value >= LevelHigh THEN
  NeedPump := TRUE;
ELSIF LT1.Value <= LevelLow THEN
  NeedPump := FALSE;
END_IF;
IF (DutyPump = 1) AND M1.Alarm THEN
  DutyPump := 2;
ELSIF (DutyPump = 2) AND M2.Alarm THEN
  DutyPump := 1;
END_IF;
M1_Start := NeedPump AND (DutyPump = 1);
M1_Stop := NOT M1_Start;
M2_Start := NeedPump AND (DutyPump = 2);
M2_Stop := NOT M2_Start;
