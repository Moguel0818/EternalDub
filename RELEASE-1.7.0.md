## 🇧🇷 Novidades da 1.7.0

Detalhes no `CHANGELOG.md`.

- **Shows / ao vivo.** No assistente, a música agora pergunta **É uma versão ao vivo?**. Respondendo *Sim*, o áudio melhor de um show (remasterizado, da mesa de som, do rádio, de um disco ao vivo) é tratado como show, não como videoclipe.
- **Só onde a forma de onda prova.** Cada pedaço do áudio do show só entra onde o som bate com o do vídeo, amostra a amostra; um pedaço que só "parecia" (o ritmo) sai. No Rock in Rio 1985 do Kid Abelha, o fim do remaster deixou de ir parar em cima da abertura da TV.
- **O som do vídeo onde o show não tem o trecho.** Abertura da TV, entrevistas, intervalos: em vez de silêncio, o som do próprio vídeo, no lugar exato, com o volume igualado e cruzamentos curtos. O resto é o áudio do show, amostra por amostra.
- **Sem "clipe".** Num show, os textos do programa falam de vídeo e de show, nos 6 idiomas.
- Motor do Blu-ray atualizado para o EternalRemux 1.1.3: os arquivos do motor agora vão iguais aos do EternalRemux (o EternalDub já lia o formato novo do FFmpeg; o resultado não muda).

**Como usar:** baixe `EternalDub-Windows-pasta.zip`, extraia e abra `EternalDub.exe`. Precisa do FFmpeg: instalado (`winget install Gyan.FFmpeg`) ou com `ffmpeg.exe` e `ffprobe.exe` na mesma pasta do `EternalDub.exe` (veja o README).

---

## 🇺🇸 What's new in 1.7.0

Details in `CHANGELOG.md`.

- **Shows / live.** In the assistant, music now asks **Is it a live version?**. Answering *Yes*, the better audio of a show (remastered, from the soundboard, from the radio, from a live album) is treated as a show, not as a music video.
- **Only where the waveform proves it.** Every piece of the show audio only goes in where its sound matches the video's, sample by sample; a piece that only "looked alike" (the rhythm) goes. On Kid Abelha's Rock in Rio 1985, the end of the remaster no longer lands over the TV opening.
- **The video's sound where the show lacks the stretch.** TV opening, interviews, breaks: instead of silence, the video's own sound, at the exact spot, with matched volume and short crossfades. The rest is the show audio, sample by sample.
- **No "clip".** In a show, the program's texts talk about video and show, in all 6 languages.
- Blu-ray engine updated to EternalRemux 1.1.3: the engine files now go in identical to EternalRemux's (EternalDub already read FFmpeg's new format; the result doesn't change).

**How to use:** download `EternalDub-Windows-pasta.zip`, extract it and open `EternalDub.exe`. FFmpeg is required: installed (`winget install Gyan.FFmpeg`) or with `ffmpeg.exe` and `ffprobe.exe` in the same folder as `EternalDub.exe` (see the README).
