// Receives '0' safe, '1' caution, '2' high risk over USB serial.
const int GREEN = 25, YELLOW = 26, RED = 27, BUZZER = 14;
int level = 0;
unsigned long lastMsg = 0;

void setup() {
  Serial.begin(115200);
  for (int pin : {GREEN, YELLOW, RED, BUZZER}) pinMode(pin, OUTPUT);
}

void loop() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c >= '0' && c <= '2') { level = c - '0'; lastMsg = millis(); }
  }
  bool lost = millis() - lastMsg > 2000;       // computer stopped talking
  bool blink = (millis() / 200) % 2;
  digitalWrite(GREEN,  !lost && level == 0);
  digitalWrite(YELLOW, lost ? blink : level == 1);  // blinking = link lost
  digitalWrite(RED,    !lost && level == 2 && blink);
  digitalWrite(BUZZER, !lost && level == 2 && blink);  // active buzzer
}
