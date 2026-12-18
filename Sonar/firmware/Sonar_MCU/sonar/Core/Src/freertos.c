/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * File Name          : freertos.c
  * Description        : Code for freertos applications
  ******************************************************************************
  * @attention
  *
  * Copyright (c) 2026 STMicroelectronics.
  * All rights reserved.
  *
  * This software is licensed under terms that can be found in the LICENSE file
  * in the root directory of this software component.
  * If no LICENSE file comes with this software, it is provided AS-IS.
  *
  ******************************************************************************
  */
/* USER CODE END Header */

/* Includes ------------------------------------------------------------------*/
#include "FreeRTOS.h"
#include "task.h"
#include "main.h"

/* Private includes ----------------------------------------------------------*/
/* USER CODE BEGIN Includes */
#include "cmsis_os2.h"
#include "app_sonar_capture.h"
#if !APP_SONAR_UI
#include "sonar_log.h"
#endif
/* USER CODE END Includes */

/* Private typedef -----------------------------------------------------------*/
/* USER CODE BEGIN PTD */

/* USER CODE END PTD */

/* Private define ------------------------------------------------------------*/
/* USER CODE BEGIN PD */

/* USER CODE END PD */

/* Private macro -------------------------------------------------------------*/
/* USER CODE BEGIN PM */

/* USER CODE END PM */

/* Private variables ---------------------------------------------------------*/
/* USER CODE BEGIN Variables */
/* 采集任务负责发射和 ADC DMA 采样。 */
osThreadId_t sonar_captureHandle;
const osThreadAttr_t sonar_capture_attributes = {
  .name = "sonar_capture",
  .stack_size = 256 * 4,
  .priority = osPriorityAboveNormal,
};

#if !APP_SONAR_UI
/* 发送任务通过 USART DMA 输出数据和中文日志。 */
osThreadId_t sonar_reportHandle;
const osThreadAttr_t sonar_report_attributes = {
  .name = "sonar_report",
  .stack_size = 512 * 4,
  .priority = osPriorityBelowNormal,
};
#endif
/* USER CODE END Variables */

/* Private function prototypes -----------------------------------------------*/
/* USER CODE BEGIN FunctionPrototypes */

/* USER CODE END FunctionPrototypes */

/* Private application code --------------------------------------------------*/
/* USER CODE BEGIN Application */

/* 在 osKernelInitialize() 之后、osKernelStart() 之前调用一次。 */
void MX_FREERTOS_Init(void)
{
#if APP_SONAR_UI
  /* 原始帧版只用一个任务，串行持有 ADC 缓冲直至 UART 发送完成。 */
  sonar_captureHandle = osThreadNew(sonar_capture_task, NULL, &sonar_capture_attributes);
  if (sonar_captureHandle == NULL) Error_Handler();
#else
  /* 先建立日志队列。 */
  if (sonar_log_init() != 0)
  {
    Error_Handler();
  }

  sonar_captureHandle = osThreadNew(sonar_capture_task, NULL, &sonar_capture_attributes);
  sonar_reportHandle = osThreadNew(sonar_report_task, NULL, &sonar_report_attributes);

  if (sonar_captureHandle == NULL || sonar_reportHandle == NULL)
  {
    Error_Handler();
  }
#endif
}

/* USER CODE END Application */

