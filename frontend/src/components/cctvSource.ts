// CCTV 타일의 영상 주소를 정한다. 선택한 카메라 한 대만 MJPEG 연속 영상을 열고
// 나머지는 최신 JPEG를 주기적으로 받는다. 브라우저의 HTTP/1.1 동시 연결(호스트당 6개)을
// 카메라 여러 대의 MJPEG가 모두 점유하지 않게 하기 위함이다.

export function cameraImageUrl(baseUrl: string, sensorId: string, frameTime: number | null, live: boolean) {
  const id = encodeURIComponent(sensorId);
  if (live) return `${baseUrl}/stream/${id}`;
  return frameTime === null ? undefined : `${baseUrl}/snapshot/${id}?frame=${frameTime}`;
}

/** 요청한 카메라가 목록에 없으면 첫 카메라를 연속 영상으로 고른다. */
export function pickLiveCamera(sensorIds: string[], requested?: string) {
  return requested && sensorIds.includes(requested) ? requested : sensorIds[0];
}
