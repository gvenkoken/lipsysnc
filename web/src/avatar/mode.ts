export type LiveMode = 'idle' | 'listening' | 'thinking' | 'speaking';

/** Avatarın durumu: yanıtın başını ve sonunu oturumun bildirdiği durum belirler; cümle arasındaki sessizlik konuşmayı
 *  bitirmez. Ses yalnızca kuyruğu kapatır: "bitti" bildirimi hoparlördeki son heceden önce gelirse (ya da kayıt
 *  oynatılıyorsa) ses sürdükçe konuşma sayılır. */
export const avatarMode = (reported: LiveMode, sound: boolean): LiveMode => sound && (reported === 'listening' || reported === 'idle') ? 'speaking' : reported;
