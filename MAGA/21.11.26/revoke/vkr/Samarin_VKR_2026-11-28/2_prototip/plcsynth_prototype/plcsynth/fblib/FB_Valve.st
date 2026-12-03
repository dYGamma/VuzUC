FUNCTION_BLOCK FB_Valve
(* On/off valve: solenoid (DO), limit switches "open" and "closed" (DI).
   AlarmCode: 1 = travel timeout, 2 = both limit switches active.
   The travel time is counted from the last change of the command.
   On alarm the solenoid is de-energized (fail-safe). *)
VAR_INPUT
  CmdOpen : BOOL;               (* TRUE = open, FALSE = close *)
  CmdReset : BOOL;
  FbOpen : BOOL;                (* TRUE = open position reached *)
  FbClosed : BOOL;              (* TRUE = closed position reached *)
  TravelTime : TIME := T#10000ms;
END_VAR
VAR_OUTPUT
  QOpen : BOOL;
  IsOpen : BOOL;
  IsClosed : BOOL;
  Alarm : BOOL;
  AlarmCode : INT;
END_VAR
VAR
  tTravel : TON;
  PrevOpen : BOOL;
END_VAR
  IF CmdReset THEN
    Alarm := FALSE;
    AlarmCode := 0;
  END_IF;
  QOpen := CmdOpen AND NOT Alarm;
  IsOpen := FbOpen AND NOT FbClosed;
  IsClosed := FbClosed AND NOT FbOpen;
  IF QOpen XOR PrevOpen THEN
    tTravel(IN := FALSE, PT := TravelTime);   (* new command: restart the travel time *)
  END_IF;
  PrevOpen := QOpen;
  tTravel(IN := (QOpen AND NOT IsOpen) OR (NOT QOpen AND NOT IsClosed), PT := TravelTime);
  IF FbOpen AND FbClosed THEN
    Alarm := TRUE;
    AlarmCode := 2;
  ELSIF tTravel.Q THEN
    Alarm := TRUE;
    AlarmCode := 1;
  END_IF;
END_FUNCTION_BLOCK
