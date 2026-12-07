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
#include "sonar_log.h"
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

/* 分析任务处理完整的采样帧。 */
osThreadId_t sonar_analysisHandle;
const osThreadAttr_t sonar_analysis_attributes = {
  .name = "sonar_analysis",
  .stack_size = 256 * 4,
  .priority = osPriorityNormal,
};

/* 发送任务通过 USART DMA 输出数据和中文日志。 */
osThreadId_t sonar_reportHandle;
const osThreadAttr_t sonar_report_attributes = {
  .name = "sonar_report",
  .stack_size = 512 * 4,
  .priority = osPriorityBelowNormal,
};
/* USER CODE END Variables */

/* Private function prototypes -----------------------------------------------*/
/* USER CODE BEGIN FunctionPrototypes */

/* USER CODE END FunctionPrototypes */

/* Private application code --------------------------------------------------*/
/* USER CODE BEGIN Application */

/* 在 osKernelInitialize() 之后、osKernelStart() 之前调用一次。 */
void MX_FREERTOS_Init(void)
{
  /* 先建立采样帧队列、日志队列和采样缓冲信号量。 */
  if (app_sonar_rtos_init() != 0)
  {
    Error_Handler();
  }

  sonar_captureHandle = osThreadNew(sonar_capture_task, NULL, &sonar_capture_attributes);
  sonar_analysisHandle = osThreadNew(sonar_analysis_task, NULL, &sonar_analysis_attributes);
  sonar_reportHandle = osThreadNew(sonar_report_task, NULL, &sonar_report_attributes);

  if (sonar_captureHandle == NULL || sonar_analysisHandle == NULL || sonar_reportHandle == NULL)
  {
    Error_Handler();
  }
}

/* USER CODE END Application */

